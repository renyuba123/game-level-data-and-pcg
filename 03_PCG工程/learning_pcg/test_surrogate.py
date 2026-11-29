import unittest

import numpy as np

from .surrogate.__main__ import conformal_radius, evaluate_gate
from .surrogate.screening import choose_batch, nondominated, screen


class SurrogateTests(unittest.TestCase):
    def test_conformal_uses_largest_scaled_error_in_each_lineage(self):
        errors = np.array([2, 18, 2, 3, 4, 5])
        scales = np.array([1, 2, 1, 1, 1, 1])
        roots = np.array([1, 1, 2, 3, 4, 5])
        self.assertEqual(conformal_radius(errors, scales, roots, .8), (9., 5))

    def test_pareto_ties_and_reserved_slots(self):
        points = np.array([[80, 50, 60, 60], [50, 80, 60, 60], [45, 45, 60, 60],
                           [80, 50, 60, 60], [45, 45, 45, 45], [50, 50, 50, 50]])
        self.assertEqual(nondominated(points).tolist(), [True, True, False, True, False, False])
        picks = choose_batch([[0, 1, 2], [3], [4, 5]], ['b', 'a', 'c', 'd', 'e', 'f'], points,
                             [1, 1, 1, 1, 4, 1], [0, 2, 1, 1, 3, 0], [2, 3, 5],
                             ['pareto', 'random', 'uncertainty'])
        self.assertEqual(picks, {'surrogate': [1, 3, 4], 'random': [2, 3, 5], 'geometry': [0, 3, 5]})

    def test_screen_logs_identical_proposals_and_equal_quota(self):
        rows = [{'layout_hash': str(i), 'root_seed': i // 2, 'Q': i,
                 'S': 20 + i, 'F': 55 - i, 'P': 80, 'D': 70} for i in range(11)]
        actual = np.array([[r[axis] for axis in 'SFPD'] for r in rows])
        config = {'proposal_cap': 4, 'reserve_denominator': 7, 'screen_repeats': 4, 'seed': 5}
        result = screen(rows, actual, np.arange(11), np.arange(11), config, 'test')
        self.assertEqual((result['quota'], result['reserved_uncertainty'], result['reserved_random']), (3, 1, 1))
        for slot in result['retrospective_shadow']:
            self.assertLessEqual(len(slot['proposals']), 4)
            self.assertTrue(set(slot['would_send'].values()).issubset(slot['proposals']))
            if slot['policy'] == 'random':
                self.assertEqual(slot['would_send']['surrogate'], slot['would_send']['random'])
        self.assertEqual(result, screen(rows, actual, np.arange(11), np.arange(11), config, 'test'))

    def test_gate_requires_both_holdouts_and_limits_axis_regression(self):
        axes = {axis: {'family': 'ridge', 'families': {'mean': {'test': {'mae': 2}},
                                                       'ridge': {'test': {'mae': 1}}}} for axis in 'SFPD'}
        config = {'gate': {'minimum_axis_improvements': 3, 'max_relative_mae_degradation': .1,
                           'min_mean_hv_gain': .003, 'min_paired_win_rate': .6}}
        advantage = {'mean_hv_gain': .004, 'paired_win_rate': .7}
        screens = {split: {'paired': {'random': advantage.copy(), 'geometry': advantage.copy()}}
                   for split in ('validation', 'test')}
        self.assertTrue(evaluate_gate(axes, screens, config)['passed'])
        screens['test']['paired']['geometry']['mean_hv_gain'] = .002
        self.assertFalse(evaluate_gate(axes, screens, config)['passed'])
        screens['test']['paired']['geometry'] = advantage
        axes['D']['families']['ridge']['test']['mae'] = 2.3
        self.assertFalse(evaluate_gate(axes, screens, config)['passed'])
