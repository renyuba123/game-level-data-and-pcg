import unittest
from unittest.mock import patch

from .pcgrl.__main__ import POLICIES, compare
from .pcgrl.env import ShellEditEnv, potential


class PCGRLTest(unittest.TestCase):
    geometry = {'f_cycle_count': 2, 'f_initial_boss_reach_ratio': .72, 'f_portal_count': 5, 'f_room_count': 4}
    proxy = {'cycles': .45, 'boss_reach': .30, 'portal_density': .25,
             'boss_reach_target': .72, 'boss_reach_tolerance': .40}
    settings = {'budget': 2, 'seed': 5, 'edit_cost': .003, 'invalid_cost': .10, 'geometry_proxy': proxy}

    def test_proxy_is_not_an_evaluator_score(self):
        self.assertAlmostEqual(potential(self.geometry, self.proxy), .45*.5+.30+.25*5/8)

    def test_environment_records_constrained_two_step_path_and_stop(self):
        kits = {'opening': ['shift_opening'], 'partition': ['move_partition'], 'topology': ['merge']}
        root = {'id': 'r', 'seed': 7, 'genome': {'a': 0}, 'layout_hash': 'a'}
        one = root | {'genome': {'a': 1}, 'layout_hash': 'b', 'realized': {'operation': ['shift_opening', 1, 2]}}
        two = one | {'genome': {'a': 2}, 'layout_hash': 'c'}
        env = ShellEditEnv(self.settings, kits)
        with patch('learning_pcg.pcgrl.env.layout_features', return_value=self.geometry), \
                patch('learning_pcg.pcgrl.env.draw_parent', return_value=[]), \
                patch('learning_pcg.pcgrl.env.offers', side_effect=[({'opening': (one, {'layout': {}})}, []),
                                                                  ({'opening': (two, {'layout': {}})}, [])]):
            obs, info = env.reset(seed=7, options={'start': (root, {'layout': {}})})
            self.assertTrue(env.observation_space.contains(obs))
            self.assertEqual(info['action_mask'].tolist(), [0, 1, 0, 0])
            _, score, done, _, info = env.step(1)
            self.assertFalse(done)
            self.assertAlmostEqual(score, -.003)
            self.assertEqual(info['action_mask'].tolist(), [1, 1, 0, 0])
            _, _, done, truncated, _ = env.step(1)
            self.assertTrue(done)
            self.assertFalse(truncated)
        self.assertEqual([(r['before'], r['after']) for r in env.steps], [('a', 'b'), ('b', 'c')])
        self.assertEqual(env.steps[-1]['termination'], 'budget_exhausted')

    def test_high_proxy_return_alone_cannot_pass_real_evidence_gate(self):
        rows = [{'method': method, 'seed': 9, 'terminal_hv': 0., 'proxy_return': n/10,
                 'status': 'COMPLETE_DRAFT', 'edits': 1, 'learned_edits': 1} for n, method in enumerate(POLICIES)]
        result = compare(rows, {'min_parents': 1, 'min_hv_advantage': .001, 'min_paired_win_rate': .6,
                                'max_completeness_drop': .1, 'min_learned_edit_share': .5})
        self.assertFalse(result['passed'])
        self.assertEqual(result['learned_edit_share'], 1)
