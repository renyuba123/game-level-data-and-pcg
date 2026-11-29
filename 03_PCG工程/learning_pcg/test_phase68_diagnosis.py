import unittest

from .pcgrl.v2.diagnosis import observation, relation


class DiagnosisTest(unittest.TestCase):
    def test_missing_axes_and_negative_increments_remain_distinct(self):
        rows = [{'delta_proxy': 0.2, 'delta_hv': -0.001, 'delta_S': None, 'delta_F': 1,
                 'delta_P': 0, 'delta_D': 2},
                {'delta_proxy': 0.1, 'delta_hv': None, 'delta_S': 1, 'delta_F': None,
                 'delta_P': 1, 'delta_D': 0}]
        result = relation(rows)
        self.assertEqual(result['delta_hv']['n'], 1)
        self.assertEqual(result['delta_hv']['proxy_up_real_down'], 1)
        self.assertIsNone(result['delta_hv']['spearman'])
        self.assertEqual(result['delta_P']['n'], 2)

    def test_v1_observation_uses_the_existing_bucket_boundaries(self):
        geom = {'f_cycle_count': 9, 'f_initial_boss_reach_ratio': .8, 'f_room_count': 6, 'f_portal_count': 10}
        self.assertEqual(observation(geom, 1, 2, [1, 0, 1, 0]), (1, 4, 2, 1, 2, 5))
