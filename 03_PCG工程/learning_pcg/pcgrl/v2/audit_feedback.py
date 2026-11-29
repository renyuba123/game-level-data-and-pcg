"""Compare bounded diagnostic feedback under splits of the archived cases."""

from itertools import combinations
from statistics import mean

import numpy as np
from scipy.stats import rankdata

from ...evidence import AXES
from .diagnosis import correlations


REWARD_FORMULAS = {
    'damage': 'd_end',
    'timely_two_phase': '0.60*d_end + 0.20*d_20 + 0.20*d_phase2',
    'pickup_followthrough': '0.55*d_end + 0.20*d_20 + 0.20*d_phase2 + 0.05*pickup_hit_10s',
}
SIGNALS = ('geometry_proxy', 'win_rate', *REWARD_FORMULAS)


def episode_feedback(row, hits, combat):
    hp = combat['boss']['hp']
    threshold = hp*combat['stalker']['split_hp_fraction']
    hp_at_20 = next((h['data']['hp'] for h in reversed(hits) if h['t'] <= 20), hp)
    end, timely = (float(np.clip(1-p/hp, 0, 1)) for p in (row['boss_hp_end'], hp_at_20))
    second = float(np.clip(1-row['boss_hp_end']/threshold, 0, 1)) if row['first_phase2_hit_s'] is not None else 0.
    return {'damage': end, 'damage_fraction_20s': timely, 'phase2_damage_fraction': second,
            'timely_two_phase': .60*end + .20*timely + .20*second,
            'pickup_followthrough': .55*end + .20*timely + .20*second + .05*row['post_pickup_boss_hit_10s']}


def contrast(values, target):
    pairs = [(x,y) for x,y in zip(values,target,strict=True) if x is not None and y is not None]
    return correlations([x for x,_ in pairs], [y for _,y in pairs])


def auc(values, complete):
    pos = sum(complete)
    neg = len(complete)-pos
    ranks = rankdata(values)
    return float((sum(r for r, flag in zip(ranks,complete,strict=True) if flag) - pos*(pos+1)/2)/(pos*neg)) if pos and neg else None


def value(episodes, signal):
    if signal == 'win_rate':
        return mean(e['result'] == 'victory' for e in episodes)
    return mean(e[signal] for e in episodes)


def candidate_summary(signal, ordered_ids, nodes, cases, values, edges):
    scores = [values[i][signal] for i in ordered_ids]
    complete = [nodes[i]['status'] == 'COMPLETE_DRAFT' for i in ordered_ids]
    relations = {k: contrast(scores, [nodes[i][k] for i in ordered_ids]) for k in (*AXES, 'Q', 'root_marginal_hv')}
    # The same outcome set supplies the full fitness. Scenario halves and policy omissions
    # check sensitivity, and do not constitute independent new matches or maps.
    cross_half = None
    omission = {}
    if signal != 'geometry_proxy':
        halves = [[value([e for e in cases[i].values() if e['scenario'] % 2 == parity], signal) for i in ordered_ids]
                  for parity in range(2)]
        cross_half = contrast(*halves)
        for policy in ('output', 'occlusion', 'supply'):
            omitted = {i:value([e for e in cases[i].values() if e['policy'] != policy], signal) for i in ordered_ids}
            flip, informative = 0, 0
            for edge in edges:
                a, b = edge['parent'], edge['child']
                baseline = values[b][signal]-values[a][signal]
                change = omitted[b]-omitted[a]
                if abs(baseline) > 1e-10:
                    informative += 1
                    flip += baseline*change < -1e-10
            omission[policy] = contrast(scores, [omitted[i] for i in ordered_ids]) | {'sign_reversals': flip, 'nonzero_edges': informative}
    edge_delta = [e['delta_feedback'][signal] for e in edges]
    hv = [e['delta_root_marginal_hv'] for e in edges]
    pair_count = 0
    same_root_disagreements = []
    for a,b in combinations(ordered_ids,2):
        if nodes[a]['root'] != nodes[b]['root']:
            continue
        x,y = nodes[a]['root_marginal_hv'], nodes[b]['root_marginal_hv']
        if x is None or y is None:
            continue
        pair_count += 1
        if (x-y)*(values[a][signal]-values[b][signal]) < -1e-10:
            higher, lower = (a,b) if values[a][signal] > values[b][signal] else (b,a)
            same_root_disagreements.append({'higher_feedback': higher, 'lower_feedback': lower,
                                             'higher_minus_lower_hv': nodes[higher]['root_marginal_hv']-nodes[lower]['root_marginal_hv']})
    same_root_disagreements.sort(key=lambda r:r['higher_minus_lower_hv'])
    uncertain = [score for score, flag in zip(scores,complete,strict=True) if not flag]
    return {'complete_auc': auc(scores,complete), 'complete_mean': mean(s for s,f in zip(scores,complete,strict=True) if f),
            'incomplete_mean': mean(uncertain), 'incomplete_min': min(uncertain), 'incomplete_max': max(uncertain),
            'distinct_incomplete_values': len({round(x,6) for x in uncertain}), 'node_relations': relations,
            'edge_relation_signed_root_hv': contrast(edge_delta,hv), 'scenario_half_stability': cross_half,
            'leave_one_policy_out': omission, 'same_root_real_hv_rank_reversals': len(same_root_disagreements),
            'same_root_hv_pairs': pair_count,
            'strongest_reversals': same_root_disagreements[:3]}


def evaluate_feedback(nodes, cases, edges):
    ids = list(nodes)
    values = {i: {'geometry_proxy': nodes[i]['geometry_proxy'],
                  **{s: value(list(cases[i].values()),s) for s in SIGNALS[1:]}} for i in ids}
    for key,row in nodes.items():
        row.update({f'feedback_{s}':v for s,v in values[key].items() if s != 'geometry_proxy'})
    for e in edges:
        a,b = e['parent'],e['child']
        e['delta_feedback'] = {s: values[b][s]-values[a][s] for s in SIGNALS}
    empirical = {s: candidate_summary(s,ids,nodes,cases,values,edges) for s in SIGNALS}
    return {'schema': 'phase68-two-level-feedback/1',
            'level1': {'decision': 'diagnostic_only', 'range': [0,1], 'aggregation': 'mean over the same 12 archived cases',
                       'definitions': {'d_end': '1 - terminal large Boss HP / initial large Boss HP',
                                       'd_20': 'verified damage fraction at min(terminal,20 seconds)',
                                       'd_phase2': 'fraction of phase 2 HP depleted, zero if no verified phase 2 hit',
                                       'pickup_hit_10s': 'at least one verified large Boss hit within 10 seconds of the first completed pickup'},
                       'candidates': REWARD_FORMULAS,
                       'risks': {'damage': 'Can prefer easy or stationary safe damage, ignores opportunity balance.',
                                 'timely_two_phase': 'Timing bonus can prefer easy early damage, diagnosis only.',
                                 'pickup_followthrough': 'May encourage unnecessary pickup or prefer resource proximity; one bounded contribution.'},
                       'guardrails': ['No reward for elapsed time, distance, repeated pickups, missed shots or harmless loops.',
                                      'Episode engine violations block learning use instead of producing a low score.',
                                      'Each policy and scenario remains visible, including death and timeout cases.',
                                      'No substitute for independent playability and difficulty checks.']},
            'level2': {'validity': 'Use only existing complete S/F/P/D and certified HV; D remains missing if unsupported.',
                       'selection': 'Unchanged four-axis Pareto, Q display only.', 'admission': 'paused'},
            'validation': {'cohort': 'same 56 layouts, 8 related families, 672 archived battles; no model fitted',
                           'causal_or_independent_validation': False, 'results': empirical}}
