import unittest

from .pcgrl.v2.path_reuse import possible_activation
from .pcgrl.v2.path_stability import path_switches, same_input


class PathStabilityChecks(unittest.TestCase):
    def test_json_roundtrip_and_control_identity(self):
        self.assertTrue(same_input({'h':[6.123031769111885e-17, 1.0], 'aim':False},
                                   {'h':[6.123031769111886e-17, 1], 'aim':False}))
        self.assertFalse(same_input({'aim':False},{'aim':0}))
        self.assertFalse(same_input({'h':.1},{'h':.101}))

    def test_track_query_branch_count_is_independent_of_jitter(self):
        rows = [{'native':{'length_m':x}} for x in (4.7, 4.8, 20.6, 20.4, 4.9)]
        self.assertEqual(path_switches(rows,'native'), {'min_m':4.7,'max_m':20.6,'jumps':2})

    def test_reuse_bound_conservatively_includes_off_mesh_jump(self):
        self.assertEqual(possible_activation([.02,.03,1.0,1.0,0], [.1,.1,.01,.1]).tolist(),
                         [False,True,True,False])
        self.assertTrue(possible_activation([.20,.20],[.0495])[0])
