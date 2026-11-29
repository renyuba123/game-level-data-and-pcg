import math
import unittest

import numpy as np

from .pcgrl.v2.fixed_input import angle_delta, player_input
from .pcgrl.v2.fixed_input_metrics import end_of_tick, portal_crossings, weapon_windows


class FixedInputEvidenceTest(unittest.TestCase):
    def test_player_controls_do_not_drive_boss_and_use_same_aim_and_fire(self):
        self.assertAlmostEqual(angle_delta(-math.pi+.1, math.pi-.1), .2)
        for fire in (True,False):
            control = player_input((1,0),.1,fire)
            self.assertEqual(control['boss_velocity'],[0,0])
            self.assertEqual(control['aim'],control['fire'])
            self.assertEqual(control['bearing'],control['heading'])

    def test_portal_plane_jitter_does_not_count_as_passage(self):
        layout = {'portals':[{'id':'door','kind':'normal','a':'hall','b':'left','segment':[[1,0],[1,1]]}]}
        only_jitter = np.array([[.7,.5],[.98,.5],[1.02,.5],[.99,.5],[.8,.5]])
        self.assertEqual(portal_crossings(layout,only_jitter,1,60),[])
        crossing = np.array([[.7,.5],[.98,.5],[1.02,.5],[1.3,.5]])
        self.assertEqual(len(portal_crossings(layout,crossing,1,60)),1)
        self.assertAlmostEqual(portal_crossings(layout,crossing,1,60)[0]['t'],1.5/60)
        outside = crossing+[0,1]
        self.assertEqual(portal_crossings(layout,outside,1,60),[])

    def test_hard_terminal_and_continuous_window_count(self):
        self.assertEqual(end_of_tick([{'hp':800}],1000,0),1000)
        self.assertEqual(end_of_tick([{'hp':800}],1000,30),800)
        ready = {'ready':True,'escape_s':.2}
        closed = {'ready':True,'escape_s':None}
        self.assertEqual(weapon_windows([ready]*14+[closed]+[ready]*15,.25,60),1)
