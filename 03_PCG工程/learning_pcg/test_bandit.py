import unittest

import numpy as np

from .bandit.__main__ import summarize
from .bandit.policy import DIMENSION, OperatorModel, choose, front, reward, volume


def record(identity, scores, status='COMPLETE_DRAFT'):
    return {'id': identity, 'layout_hash': identity, 'scores': dict(zip('SFPD', scores)), 'status': status}


class ContextualBanditTest(unittest.TestCase):
    settings = {'seed': 42, 'ridge': 3., 'exploration': .25, 'ucb': .35, 'reward_scale': .01}
    arms = ('opening', 'partition', 'topology')

    def test_front_reward_uses_shared_anchors_and_ignores_missing_evidence(self):
        anchors = front([record('A', [50, 50, 50, 50]), record('B', [20, 50, 50, 50]),
                         record('C', [20, 80, 50, 50])])
        self.assertEqual({r['id'] for r in anchors}, {'A', 'C'})
        self.assertAlmostEqual(volume(anchors), .0775)
        self.assertAlmostEqual(reward(anchors, record('D', [50, 80, 50, 50])), .0225)
        self.assertEqual(reward(anchors, record('missing', [None] * 4, 'UNCERTAIN')), 0)

    def test_mask_and_propensities_are_exact_and_replayable(self):
        x = np.ones(DIMENSION).tolist()
        model = OperatorModel(self.arms, self.settings)
        model.record('opening', x, .01)
        options = {'opening': x, 'partition': x}
        def run(method, options):
            return choose(method, options, self.arms, model, model, self.settings, 0, 'r1')
        first = run('action_mean', options)
        self.assertEqual(first, run('action_mean', options))
        self.assertEqual(first['probabilities'], {'opening': .875, 'partition': .125, 'topology': 0})
        self.assertEqual(run('random', options)['probabilities']['opening'], .5)
        self.assertEqual(run('bandit', {'topology': x})['probability'], 1)
        self.assertIsNone(run('bandit', {})['arm'])

    def test_model_only_updates_the_observed_arm(self):
        model = OperatorModel(self.arms, self.settings)
        x = np.zeros(DIMENSION)
        x[0] = 1
        before = {arm: model.estimate(arm, x) for arm in self.arms}
        model.record('topology', x, .012)
        self.assertGreater(model.estimate('topology', x)['mean'], before['topology']['mean'])
        self.assertLess(model.estimate('topology', x)['bonus'], before['topology']['bonus'])
        self.assertEqual(before['partition'], model.estimate('partition', x))

    def test_forced_offers_consume_budget_but_do_not_support_gate(self):
        row = {m: {'status': 'COMPLETE_DRAFT', 'reward': .01, 'arm': 'opening'}
               for m in ('random', 'action_mean', 'bandit')}
        gate = {'min_rankable_parents': 1, 'min_rankable_rounds': 1, 'min_mean_hv_advantage': .001,
                'min_paired_win_rate': .6, 'max_completeness_drop': .1, 'min_topology_coverage_ratio': .8}
        stats = summarize([{'outcomes': [{'rankable': False, 'methods': row}]}], {m: [] for m in row}, gate)
        self.assertEqual(stats['methods']['bandit']['requests'], 1)
        self.assertEqual(stats['rankable_parents'], 0)
        self.assertFalse(stats['passed'])
