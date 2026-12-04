import unittest
from unittest.mock import patch

from combat_pcg.contracts import ContractError
from combat_pcg.godot_batch import BACKEND, godot_report, read_result
from full_pcg.common import digest
from .pcgrl.v2.navigation_diff import BOSS_FACTOR, OLD_FACTOR, candidate_identity, region_edges
from .pcgrl.v2.navigation_waypoints import selected_backwards


class Phase68NavigationTests(unittest.TestCase):
    def test_rollback_measures_requested_motion_even_after_projected_origin(self):
        chase = {'selected_by': 'sweep', 'queries': [{'from': [0, 0, 1]}],
                 'path': [[0, 0, 1], [0, 0, 0.97], [0, 0, 3.1]], 'selected': [0, 0, 0.97]}
        self.assertTrue(selected_backwards(chase))
        self.assertFalse(selected_backwards(chase | {'selected': [0, 0, 3.1]}))
        self.assertFalse(selected_backwards(chase | {'selected_by': 'fallback'}))

    def test_rasterization_can_discard_a_shared_edge(self):
        a, b, c = (13.015807486, 5.465372827), (13.0156425, 3.199508635), (13.0156425, 5.465273938)
        triangles = [[a, b, c], [b, a, (15.085617563, 4.419684215)]]
        self.assertEqual(region_edges(triangles, 1, OLD_FACTOR), ({(0, 0)}, 1))
        self.assertEqual(region_edges(triangles, 1, BOSS_FACTOR), ({(0, 1)}, 0))
        self.assertEqual(region_edges(triangles, 1, BOSS_FACTOR), region_edges(triangles, 1))

    def test_candidate_is_keyed_by_engine_source_and_closed_to_training(self):
        legacy = {'backend': BACKEND, 'package_hash': 'a'*64}
        candidate = candidate_identity(legacy, 'b'*64, 'c'*64)
        self.assertNotEqual(candidate['cache_key'], digest(legacy))
        self.assertNotEqual(candidate['cache_key'], candidate_identity(legacy, 'b'*64, 'd'*64)['cache_key'])
        self.assertNotEqual(candidate['cache_key'], candidate_identity(legacy, 'd'*64, 'c'*64)['cache_key'])
        self.assertFalse(candidate['admitted_for_evaluation'])
        self.assertFalse(candidate['admitted_for_training'])

    def test_legacy_episode_reader_and_scorer_reject_candidate_schema(self):
        from pathlib import Path

        revised = candidate_identity({'backend': BACKEND}, 'b'*64, 'c'*64)
        with patch('combat_pcg.godot_batch.read', return_value={'schema': revised['backend']}):
            with self.assertRaisesRegex(ContractError, 'wrong engine episode'):
                read_result(None, {}, {})
        with patch('combat_pcg.godot_batch.read', side_effect=[{}, {}, {'recipe': revised, 'complete': True}]):
            with self.assertRaisesRegex(ContractError, 'incomplete Godot batch'):
                godot_report(None, None, Path('unused'), None)
