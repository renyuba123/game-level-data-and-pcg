import unittest
from unittest.mock import patch

import networkx as nx
import numpy as np
from pymoo.indicators.hv import HV

from .edit_gain.__main__ import draw_parent
from .edit_gain.analysis import delta, exact_topologies, fit, gain, grade, screen_cohorts


class EditGainTests(unittest.TestCase):
    def test_single_child_marginal_hv_matches_pymoo(self):
        parent, child = np.array([80, 30, 90, 18]), np.array([63, 70, 70, 16])
        hv = HV(ref_point=np.ones(4))
        self.assertAlmostEqual(gain(parent, child), hv(1 - np.array([parent, child]) / 100) - hv(1 - parent[None] / 100))
        self.assertAlmostEqual(gain(parent, parent / 2), 0.)

    def test_preregistered_offers_are_seeded_and_unavailable_is_explicit(self):
        parent = {'id': 'r1', 'seed': 272, 'split': 'test', 'genome': {}}
        config = {'seed': 3, 'arms': {'first': ['shift_opening'], 'second': ['split']}}
        offers = [('shift_opening', 'a', 'b'), ('shift_opening', 'b', 'c')]
        with patch('learning_pcg.edit_gain.__main__.proposals', return_value=offers):
            batch = draw_parent(parent, {'layout': {}}, config)
        with patch('learning_pcg.edit_gain.__main__.proposals', return_value=offers[::-1]):
            self.assertEqual(draw_parent(parent, {'layout': {}}, config), batch)
        self.assertEqual([r['offer_count'] for r in batch], [2, 0])
        self.assertIsNone(batch[1]['action'])

    def test_partial_evidence_is_never_a_zero_delta_label(self):
        parent = {'scores': {'S': 60, 'D': 42}}
        self.assertIsNone(delta(parent, {'scores': None}, 'S'))
        self.assertIsNone(delta(parent, {'scores': {'D': None}}, 'D'))
        self.assertEqual(delta(parent, {'scores': {'S': 61}}, 'S'), 1)

    def test_equal_quota_retains_failed_offers_and_graphs_ignore_room_names(self):
        def record(name, state, delta_s, gain_value, count):
            predicted = {'S': delta_s, 'F': 0, 'P': 0, 'D': 0}
            return {'id': name, 'status': state, 'hv_gain': gain_value, 'offer_count': count,
                    'class_graph': None, 'prior': predicted, 'predicted': predicted,
                    'prior_complete': .9, 'predicted_complete': .9}
        good = record('one', 'COMPLETE_DRAFT', 3, .01, 1)
        failed = record('two', 'INVALID', 0, 0, 3)
        group = {'choices': [good, failed], 'baseline': [50] * 4, 'root': 'r', 'seed': 1}
        config = {'seed': 6, 'random_repeats': 16, 'bootstrap_repeats': 12}
        report = screen_cohorts([group], config, 'test')
        self.assertEqual(report['quota_per_parent'], 1)
        self.assertAlmostEqual(report['methods']['random']['mean_hv'], .0025)
        self.assertAlmostEqual(report['methods']['random']['completeness'], .25)
        self.assertEqual(report['pairs'][0]['learned'], 'one')
        a, b = nx.path_graph(4), nx.cycle_graph(4)
        c = nx.relabel_nodes(a, {i: str(i) for i in a})
        self.assertEqual(exact_topologies([{'class_graph': g} for g in (a, b, c)]), 2)

    def test_gate_enforces_effect_and_coverage(self):
        gate = {'gate': {'min_parent_groups': {'train': 1, 'validation': 1, 'test': 1},
                         'min_hv_advantage': .001, 'min_effective_advantage': .15, 'min_paired_win_rate': .6,
                         'max_completeness_drop': .1, 'min_topology_coverage_ratio': .8}}
        splits = {split: {'rankable': 2} for split in ('train', 'validation', 'test')}
        gap = {'mean_hv_gain': .02, 'paired_hv_win_rate': .8, 'effective_advantage': 0,
               'paired_effective_win_rate': 0}
        coverage = {'completeness': 1, 'topologies': 2}
        screen = {'methods': {'learned': coverage.copy(), 'random': coverage}, 'advantages': {'random': gap}}
        self.assertTrue(grade({'test': screen}, splits, gate)['passed'])
        screen['methods']['learned']['topologies'] = 1
        self.assertFalse(grade({'test': screen}, splits, gate)['passed'])

    def test_grouped_training_handles_missing_geometry_and_unseen_target(self):
        samples = [{'seed': i // 2, 'status': 'COMPLETE_DRAFT' if i % 2 else 'INVALID',
                    'features': {'target': 'known', 'area': float(i), 'opening_distance': np.nan},
                    'delta': dict.fromkeys('SFPD', float(i)) if i % 2 else dict.fromkeys('SFPD')}
                   for i in range(12)]
        models, risk, alphas = fit(samples, {'ridge_alphas': [3, 30, 300]})
        x = [{'target': 'unseen', 'area': 6., 'opening_distance': np.nan}]
        self.assertTrue(all(np.isfinite(model.predict(x)).all() for model in models.values()))
        self.assertIn(alphas['D'], (3, 30, 300))
        self.assertAlmostEqual(risk.predict_proba(x)[0].sum(), 1.)
