import unittest

from .pcgrl.v2.audit_feedback import auc, episode_feedback
from .pcgrl.v2.combat_audit import aggregate, delta, max_run, observable_outcome


class ArchivedCombatAuditTest(unittest.TestCase):
    def test_observed_outcomes_are_staged_and_timeouts_use_tail_damage(self):
        self.assertEqual(observable_outcome('death', 1, 10, 50), 'early_phase1_death')
        self.assertEqual(observable_outcome('death', 1, 11, 50), 'later_phase1_death')
        self.assertEqual(observable_outcome('death', 2, 9, 50), 'phase2_death')
        self.assertEqual(observable_outcome('timeout', 1, 180, 0), 'timeout_no_tail_damage')
        self.assertEqual(observable_outcome('timeout', 2, 180, 50), 'timeout_with_tail_damage')

    def test_missing_observation_and_measured_zero_do_not_merge(self):
        rows = [{'first_pickup_s': None, 'first_phase2_hit_s': None, 'split_s': None}]
        self.assertIsNone(aggregate(rows, 'first_pickup_s'))
        self.assertEqual(aggregate(rows, 'phase2_hit'), 0)
        self.assertIsNone(delta(None, 0))
        self.assertEqual(delta(0, 0), 0)
        self.assertEqual(max_run([True, True, False, True]), 2)

    def test_partial_progress_without_win_or_pickup(self):
        combat = {'boss': {'hp': 1000}, 'stalker': {'split_hp_fraction': .5}}
        row = {'boss_hp_end': 350, 'first_phase2_hit_s': 40, 'post_pickup_boss_hit_10s': 0}
        hits = [{'t': 5, 'data': {'hp': 850}}, {'t': 30, 'data': {'hp': 500}},
                {'t': 40, 'data': {'hp': 350}}]
        result = episode_feedback(row, hits, combat)
        self.assertAlmostEqual(result['damage'], .65)
        self.assertAlmostEqual(result['damage_fraction_20s'], .15)
        self.assertAlmostEqual(result['phase2_damage_fraction'], .30)
        self.assertAlmostEqual(result['timely_two_phase'], .48)

    def test_exhausted_time_and_pickup_without_damage_have_zero_reward(self):
        combat = {'boss': {'hp': 1000}, 'stalker': {'split_hp_fraction': .5}}
        row = {'boss_hp_end': 1000, 'first_phase2_hit_s': None, 'post_pickup_boss_hit_10s': 0,
               'duration_s': 180, 'pickups': 6, 'distance_player_m': 200, 'shots': 20}
        self.assertTrue(all(v == 0 for v in episode_feedback(row, [], combat).values()))

    def test_auc_handles_tied_values_and_reports_undefined(self):
        self.assertEqual(auc([5, 5], [True, False]), .5)
        self.assertEqual(auc([1, 2, 3, 4], [False, False, True, True]), 1)
        self.assertIsNone(auc([1, 2], [True, True]))
