import unittest

import numpy as np

from .pcgrl.v2.nav3_battle_metrics import door_audit, health_trace, tracking_flags


class Nav3BattleMetricsTests(unittest.TestCase):
    def test_boss_uses_prior_frame_door_state(self):
        episode = {'physics_hz': 60, 'events': [{'kind': 'portal_open', 'step': 60, 'data': {'id': 'gate_5'}}]}
        passage = {'portal': 'gate_5', 'kind': 'through', 't': 1.0}
        violations, _ = door_audit(episode, {'boss': [passage]})
        self.assertEqual(len(violations), 1)
        violations, _ = door_audit(episode, {'boss': [passage | {'t': 1.01}]})
        self.assertEqual(violations, [])

    def test_window_crossing_requires_player_vault(self):
        episode = {'physics_hz':60,'events':[{'kind':'vault_start','step':30,'data':{'id':'gate_1'}},
                                            {'kind':'vault_end','step':69,'data':{'id':'gate_1'}}]}
        passage = {'portal':'gate_1','kind':'window','t':.8}
        violations, _ = door_audit(episode, {'boss':[passage],'player':[passage]})
        self.assertEqual([v['actor'] for v in violations], ['boss'])

    def test_motion_screen_excludes_smash_and_attack_range(self):
        points = np.zeros((61, 2))
        close = np.full_like(points, .05)
        far = np.full_like(points, 3.0)
        episode = {'physics_hz':60,'combat':{'boss':{'grab_range_m':1.2}},'events':[]}
        self.assertEqual(tracking_flags(points,close,episode)['stalls'], [])
        self.assertEqual(tracking_flags(points,far,episode)['stalls'], [[0,60]])
        smashing = episode | {'events':[{'kind':'smash_start','step':1}]}
        self.assertEqual(tracking_flags(points,far,smashing)['stalls'], [])
        points[1::2,0] = .03
        self.assertEqual(tracking_flags(points,far,episode)['oscillations'], [[0,60]])

    def test_hp_series_preserves_exact_damage_and_end(self):
        self.assertEqual(health_trace(1000,[{'hp':1000},{'hp':949},{'hp':949}],60),
                         [[0,1000],[2/60,949],[3/60,949]])
