"""Diagnose V1 with certified, protocol-matched archived comparisons."""

from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path
from statistics import mean

import numpy as np
from scipy.stats import pearsonr, spearmanr

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from full_pcg.common import ROOT, digest, read, write
from full_pcg.shell_pilot import eligible, load_packet
from ...__main__ import OUTPUT, csv_text
from ...bandit.__main__ import checked_warm_receipt
from ...bandit.policy import reward
from ...dataset import layout_features
from ...evidence import AXES, SCHEMA, evaluator_identity, trial_header
from ..env import ShellEditEnv, potential


LEARNING = OUTPUT / 'learning'
V1 = 'phase6_pcgrl_two_step_v1'
BANDIT = 'phase6_contextual_bandit_v1'
EDITS = 'phase6_paired_edits_measured_v1'
EPS = 1e-10


def correlations(x, y):
    if len(x) < 3 or np.ptp(x) < EPS or np.ptp(y) < EPS:
        return {'n': len(x), 'pearson': None, 'spearman': None}
    return {'n': len(x), 'pearson': float(pearsonr(x, y).statistic), 'spearman': float(spearmanr(x, y).statistic)}


def relation(rows, signal='delta_proxy'):
    columns = ('delta_hv', *[f'delta_{axis}' for axis in AXES])
    result = {}
    for column in columns:
        pairs = [(r[signal], r[column]) for r in rows if r[column] is not None and r.get(signal) is not None]
        result[column] = correlations([a for a, _ in pairs], [b for _, b in pairs]) | {
            'proxy_up': sum(a > EPS for a, _ in pairs),
            'proxy_up_real_down': sum(a > EPS and b < -EPS for a, b in pairs),
            'proxy_up_no_real_gain': sum(a > EPS and b <= EPS for a, b in pairs)}
    return result


def observation(geom, remaining, previous, mask):
    return (remaining, min(4, geom['f_cycle_count']), min(2, int(3*geom['f_initial_boss_reach_ratio'])),
            min(2, int(geom['f_portal_count']/geom['f_room_count'])), previous,
            sum(int(bit) << i for i, bit in enumerate(mask)))


def open_archive(name):
    folder = LEARNING / name
    return folder, read(folder/'registration.json'), read(folder/'config_snapshot.json')


def catalog(archive, identity, expected_conditions):
    folder, registry, spec = archive
    if evaluator_identity(registry, spec | {'schema': SCHEMA}) != identity:
        return {}, {'source': folder.name, 'status': 'different_evaluator'}
    records = {}
    for f in sorted((folder/'requests').glob('*.json')):
        r, layout = checked_warm_receipt(folder, f.stem, registry, spec)
        if layout is not None:
            require(r['conditions_hash'] == expected_conditions, f'actual evaluation differs in {folder.name}')
        records[r['id']] = (r, layout)
    return records, {'source': folder.name, 'status': 'same_evaluator_and_conditions', 'records': len(records)}


def comparison(before, after, start, action, source, geometric):
    original, original_layout = before
    child, child_layout = after
    root, _ = start
    if not eligible(root) or child_layout is None or original_layout is None:
        return None
    before_hv = reward([root], original) if eligible(original) else None
    after_hv = reward([root], child) if eligible(child) else None
    return {'source': source, 'seed': root['seed'], 'action': action, 'before': original['layout_hash'],
            'after': child['layout_hash'], 'before_status': original['status'], 'after_status': child['status'],
            'delta_proxy': geometric(child_layout) - geometric(original_layout), 'net_proxy': None,
            'delta_hv': after_hv-before_hv if before_hv is not None and after_hv is not None else None,
            **{f'delta_{axis}': child['scores'][axis]-original['scores'][axis]
               if original['scores'][axis] is not None and child['scores'][axis] is not None
               and child['status'] != 'INVALID' else None for axis in AXES}}


def archive_diagnostics():
    v1, reg, spec = open_archive(V1)
    identity = evaluator_identity(reg, spec | {'schema': SCHEMA})
    config = read(ROOT/'configs/phase6_pcgrl_v1.json')
    expected = read(v1/'metrics.json')['conditions_sha256']
    paths, training = read(v1/'decisions.json'), read(v1/'training.json')
    train_sessions = training['episodes']
    arms = read(ROOT/'configs/phase6_edits_v1.json')['arms']
    arm_index = {arm: i for i, arm in enumerate(['stop', *sorted(arms)])}
    receipts, audits = {}, []
    for name in (V1, BANDIT, EDITS):
        receipts[name], audit = catalog(open_archive(name), identity, expected)
        audits.append(audit)
    for name in ('shell_targeted_g4_b0_v1', 'shell_targeted_g4_b0_v1r', 'shell_targeted_g4_b1_v1',
                 'shell_targeted_g4_c_v1', 'shell_topology_explore_g4_v1'):
        location = OUTPUT/'runs'/name
        if (location/'registration.json').is_file():
            _, _, other = trial_header(location)
            diff = [k for k in identity if identity[k] != other[k]]
            audits.append({'source': name, 'status': 'context_only', 'protocol_differences': diff,
                           'reason': 'genetic samples lack the V1 stopped-state offer mask'})
    by_hash = {r['layout_hash']: (r, layout) for rows in receipts.values() for r, layout in rows.values() if layout}
    parents = {r['seed']: (r, layout) for r, layout in receipts[BANDIT].values() if 'parent_id' not in r}

    def geometry(key):
        if key not in geometries:
            layout = read(v1/'layouts'/f'{key}.json')
            require(layout['layout_hash'] == key and digest({k:v for k,v in layout.items() if k != 'layout_hash'}) == key,
                    f'bad V1 layout {key}')
            geometries[key] = layout_features(layout)
        return geometries[key]

    def geometric(layout):
        return potential(layout_features(layout), config['geometry_proxy'])

    geometries, states, observed, transitions, endings, test_pairs, offers = {}, defaultdict(set), defaultdict(dict), {}, [], {}, {}
    split_state = defaultdict(set)
    for split, sequences in [('train', train_sessions), ('test', paths)]:
        for sequence in sequences:
            remain, previous = config['budget'], len(arm_index)
            for step in sequence['steps']:
                key, new = step['before'], step['after']
                obs = observation(geometry(key), remain, previous, step['mask'])
                require(abs(potential(geometry(key), config['geometry_proxy'])-step['proxy_before']) < EPS,
                        'V1 proxy cannot be reproduced')
                split_state[split].add(obs)
                states[obs].add(key)
                offers.setdefault((split, key), step['attempts'])
                if step['operation']:
                    remain -= 1
                    previous = arm_index[step['action']]
                    if split == 'test' and key in by_hash and new in by_hash:
                        row = comparison(by_hash[key], by_hash[new], parents[sequence['seed']],
                                         step['operation']['operation'][0], 'v1_measured_step', geometric)
                        if row:
                            row['net_proxy'] = step['proxy_reward']
                            transitions[key, new] = row
                            if row['delta_hv'] is not None:
                                observed[obs, step['action']][key, new] = row['delta_hv']
            if split == 'test':
                end = sequence['terminal']
                start = parents[sequence['seed']]
                require(end in by_hash, 'missing certified V1 terminal')
                action = ' + '.join(s['operation']['operation'][0] for s in sequence['steps'] if s['operation'])
                row = comparison(start, by_hash[end], start, action, V1, geometric)
                row['net_proxy'] = sequence['proxy_return']
                # Compare layouts once; retain the least costly recorded path to equivalent geometry.
                existing = test_pairs.get((sequence['seed'], end))
                if existing is None or row['net_proxy'] > existing['net_proxy']:
                    test_pairs[sequence['seed'], end] = row

    # Reconstruct V1's stopping decisions and compare exact offers with any certified endpoints available.
    table = {(tuple(r['state']), r['action']): r for r in training['final_table']}
    bandit_path = LEARNING/BANDIT
    env = ShellEditEnv(config, arms)
    for path in paths:
        if path['method'] != 'pcgrl':
            continue
        start, _ = parents[path['seed']]
        obs, info = env.reset(options={'start': (start, load_packet(bandit_path, start['layout_hash']))})
        for step in path['steps']:
            require(info['layout_hash'] == step['before'] and info['action_mask'].tolist() == step['mask'], 'V1 mask differs')
            if step['action'] == 'stop':
                current = by_hash[step['before']]
                candidates = []
                for arm, (candidate, _) in env.candidates.items():
                    key = candidate['layout_hash']
                    value = comparison(current, by_hash[key], parents[path['seed']], candidate['action'][0], V1, geometric) if key in by_hash else None
                    candidates.append({'arm': arm, 'operation': candidate['action'], 'layout_hash': key,
                                       'net_proxy_gain': env.greedy(arm_index[arm]),
                                       'measured_increment': value['delta_hv'] if value else None,
                                       'learned': table.get((tuple(obs.tolist()), arm_index[arm]))})
                endings.append({'seed': path['seed'], 'stop_state_layout': step['before'], 'decision': step['decision'],
                                'stop_estimate': table.get((tuple(obs.tolist()), 0)), 'candidates': candidates})
            obs, _, _, _, info = env.step(arm_index[step['action']])
            require(info['layout_hash'] == step['after'], 'V1 replay layout differs')

    secondary = {}
    for name in (EDITS, BANDIT):
        records = receipts[name]
        rows = []
        for receipt, layout in records.values():
            if receipt.get('parent_id') in records and layout:
                start = records[receipt['parent_id']]
                row = comparison(start, (receipt, layout), start, receipt['action'][0], name, geometric)
                if row:
                    rows.append(row)
        secondary[name] = rows
    rows = list(test_pairs.values())
    reversals = []
    for a, b in combinations(rows, 2):
        if a['seed'] != b['seed'] or a['delta_hv'] is None or b['delta_hv'] is None:
            continue
        low, high = sorted([a, b], key=lambda r:r['delta_proxy'])
        if high['delta_proxy']-low['delta_proxy'] > EPS:
            reversals.append({'seed': low['seed'], 'lower_proxy': low, 'higher_proxy': high,
                              'hv_difference': high['delta_hv']-low['delta_hv']})
    same_state = [{'state': key, 'arm': arm, 'n': len(values), 'min_hv': min(values.values()), 'max_hv': max(values.values())}
                  for (key, arm), values in observed.items() if len(values) > 1]
    actions = {}
    for split in split_state:
        examined = [a for (s,_), batch in offers.items() if s == split for a in batch]
        realized = [r['layout_hash'] for r in examined if r['layout_hash']]
        actions[split] = {'states_with_offers': sum(s == split for s,_ in offers), 'statuses': dict(Counter(a['status'] for a in examined)),
                          'concrete_offers_by_family': dict(Counter(a['arm'] for a in examined)),
                          'distinct_targets': len({tuple(a['action'][1:]) for a in examined if a['action']}),
                          'realized_offers': len(realized), 'repeat_layout_offers': len(realized)-len(set(realized)),
                          'operation_attempts': dict(Counter(a['action'][0] for a in examined if a['action']))}
    all_data = rows + list(transitions.values()) + [r for data in secondary.values() for r in data]
    return {'reward_correlation': {'audit': audits, 'v1_terminals': relation(rows), 'v1_steps': relation(list(transitions.values())),
                                   'v1_terminals_net_reward': relation(rows, 'net_proxy'),
                                   'v1_steps_net_reward': relation(list(transitions.values()), 'net_proxy'),
                                   'same_root_comparable_pairs': len(reversals),
                                   'higher_proxy_lower_measured_pairs': sum(x['hv_difference'] < -EPS for x in reversals),
                                   'counterexamples': sorted(reversals, key=lambda r:r['hv_difference'])[:6],
                                   'secondary': {name: relation(group) for name, group in secondary.items()},
                                   'by_operation': {name: relation([r for r in rows if r['action'] == name])
                                                    for name in sorted({r['action'] for r in rows})}},
            'state_coverage': {'unique_states': len(states), 'aliased_states': sum(len(x)>1 for x in states.values()),
                               'unique_state_layout_pairs': sum(map(len, states.values())),
                               'pairs_in_aliased_states': sum(len(x) for x in states.values() if len(x)>1),
                               'train_states': len(split_state['train']), 'test_states': len(split_state['test']),
                               'test_states_seen': len(split_state['train'] & split_state['test']),
                               'q_visits_distribution': dict(Counter(r['visits'] for r in training['final_table'])),
                               'test_fallback_edits': sum(s['decision']=='unseen_state_greedy' for p in paths if p['method']=='pcgrl'
                                                           for s in p['steps'] if s['operation']),
                               'same_state_action_measured_spread': same_state},
            'action_coverage': actions, 'termination_analysis': {'paths': endings, 'edit_cost': config['edit_cost']},
            'rows': all_data}


def figures(output, data):
    import matplotlib

    matplotlib.use('Agg')
    from matplotlib import pyplot as plt

    rows = [r for r in data['rows'] if r['source'] == V1 and r['delta_hv'] is not None]
    fig, ax = plt.subplots(1, 2, figsize=(10, 4.2), constrained_layout=True)
    ax[0].scatter([r['delta_proxy'] for r in rows], [r['delta_hv'] for r in rows], color='#246779', alpha=.8)
    ax[0].axvline(0, color='#89939b', linestyle='--', linewidth=1)
    ax[0].set(xlabel='Change in V1 geometric potential', ylabel='Measured marginal Pareto HV', title='Certified V1 endpoints')
    ax[1].hist([r['delta_hv'] for r in rows if r['delta_proxy'] <= EPS], bins=8, alpha=.7, label='Potential not higher')
    ax[1].hist([r['delta_hv'] for r in rows if r['delta_proxy'] > EPS], bins=8, alpha=.7, label='Higher potential')
    ax[1].set(xlabel='Measured marginal Pareto HV', ylabel='Layouts', title='Measured gain by proxy direction')
    ax[1].legend(fontsize=8)
    fig.savefig(output/'reward_diagnostic.svg')
    fig.savefig(output/'reward_diagnostic.png', dpi=170)
    plt.close(fig)


def main():
    output = LEARNING/'phase68_diagnosis_v1'
    output.mkdir(parents=True, exist_ok=True)
    results = archive_diagnostics()
    rows = results.pop('rows')
    (output/'diagnostic_comparisons.csv').write_text(csv_text(rows), encoding='utf-8')
    figures(output, results | {'rows': rows})
    for key, value in results.items():
        write(output/f'{key}.json', value)
    write(output/'manifest.json', {'formal_requests': 0, 'new_evaluations': 0, 'geometry_only_replay': True,
                                     'code_sha256': file_hash(Path(__file__)), 'rows': len(rows),
                                     'sources': {name: file_hash(LEARNING/name/'registration.json') for name in (V1, EDITS, BANDIT)}})
    print(output)


if __name__ == '__main__':
    main()
