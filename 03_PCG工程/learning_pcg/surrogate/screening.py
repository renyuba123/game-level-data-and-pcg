"""Compare equal-proposal, equal-quota archived surrogate recommendations."""

from collections import Counter
from math import ceil
from random import Random

import numpy as np
from pymoo.indicators.hv import HV

from ..evidence import AXES


def nondominated(points):
    dominates = np.all(points[:, None] >= points[None, :], axis=-1) & np.any(points[:, None] > points[None, :], axis=-1)
    return ~np.any(dominates, axis=0)


def choose_batch(batches, ids, predictions, uncertainty, heuristic, random_draws, roles):
    choices = {key: [] for key in ('surrogate', 'random', 'geometry')}
    for batch, choose_random, role in zip(batches, random_draws, roles, strict=True):
        choices['random'].append(choose_random)
        choices['geometry'].append(min(batch, key=lambda i: (heuristic[i], ids[i])))
        if role == 'random':
            chosen = choose_random
        elif role == 'uncertainty':
            chosen = min(batch, key=lambda i: (-uncertainty[i], ids[i]))
        else:
            front = np.asarray(batch)[nondominated(predictions[batch])]
            # Break Pareto ties by the candidate's own predicted box volume, never by display Q.
            chosen = min(front, key=lambda i: (-float(np.prod(predictions[i] / 100)), ids[i]))
        choices['surrogate'].append(chosen)
    return choices


def screen(rows, predicted, uncertainty, heuristic, config, label):
    ids = [r['layout_hash'] for r in rows]
    truth = np.array([[r[axis] for axis in AXES] for r in rows], dtype=float)
    actual_front = set(np.flatnonzero(nondominated(truth)))
    q_rank = sorted(range(len(rows)), key=lambda i: (-rows[i]['Q'], ids[i]))
    high_q = set(q_rank[:ceil(len(rows) / 4)])
    hv = HV(ref_point=np.ones(len(AXES)))
    full_hv = float(hv(1 - truth / 100))
    count = ceil(len(rows) / config['proposal_cap'])
    reserve = max(1, count // config['reserve_denominator']) if count >= 3 else 0
    role_template = ['uncertainty'] * reserve + ['random'] * reserve + ['pareto'] * (count - 2 * reserve)
    trial_scores = {name: [] for name in ('surrogate', 'random', 'geometry')}
    selected, replay = Counter(), []
    for trial in range(config['screen_repeats']):
        rng = Random(f"{config['seed']}:{label}:{trial}")
        order, roles = list(range(len(rows))), role_template.copy()
        rng.shuffle(order)
        rng.shuffle(roles)
        limit = config['proposal_cap']
        batches = [order[start:start+limit] for start in range(0, len(rows), limit)]
        random_draws = [rng.choice(batch) for batch in batches]
        picks = choose_batch(batches, ids, predicted, uncertainty, heuristic, random_draws, roles)
        selected.update(picks['surrogate'])
        for method, indices in picks.items():
            trial_scores[method].append({'hv': float(hv(1 - truth[indices] / 100)),
                                         'pareto_recall': len(actual_front.intersection(indices)) / len(actual_front),
                                         'top_q_recall': len(high_q.intersection(indices)) / len(high_q),
                                         'best_actual_q': max(rows[i]['Q'] for i in indices)})
        if trial == 0:
            replay = [{'slot': slot, 'policy': role, 'proposals': [ids[i] for i in batch],
                       'would_send': {key: ids[value[slot]] for key, value in picks.items()}}
                      for slot, (batch, role) in enumerate(zip(batches, roles, strict=True))]
    summaries = {method: {metric: float(np.mean([row[metric] for row in records])) for metric in records[0]}
                 for method, records in trial_scores.items()}
    paired = {}
    for comparator in ('random', 'geometry'):
        gaps = np.array([a['hv'] - b['hv'] for a, b in zip(trial_scores['surrogate'], trial_scores[comparator], strict=True)])
        paired[comparator] = {'mean_hv_gain': float(np.mean(gaps)), 'paired_win_rate': float(np.mean(gaps > 1e-12)),
                              'partition_gain_p10_p90': np.quantile(gaps, [.1, .9]).tolist()}
    missed = [{'layout_hash': ids[i], 'root_seed': rows[i]['root_seed'], 'actual_Q': rows[i]['Q'],
               'actual_Pareto': bool(i in actual_front), 'selected_fraction': selected[i] / config['screen_repeats']}
              for i in sorted(actual_front | high_q, key=lambda i: (selected[i], -rows[i]['Q'], ids[i]))[:12]]
    return {'pool_size': len(rows), 'root_seeds': len({r['root_seed'] for r in rows}), 'maximum_proposals': config['proposal_cap'],
            'quota': count, 'reserved_uncertainty': reserve, 'reserved_random': reserve, 'full_pool_hv': full_hv,
            'true_front_size': len(actual_front), 'repeats': config['screen_repeats'], 'methods': summaries,
            'paired': paired, 'retrospective_shadow': replay, 'potential_false_negatives': missed}
