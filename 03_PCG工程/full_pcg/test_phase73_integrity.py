import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from combat_pcg.contracts import ContractError
from .phase73_integrity import budget, certified, decision
from .common import write, read, digest
from .multiscale_audit import sha
from .shell_pilot import select, pareto
from .single_parent.operators import sampling_pool


class Integrity(unittest.TestCase):
    def test_reviewed_archives_are_bound_to_exact_gate(self):
        from .phase73_run import OUT
        reviews = sorted(OUT.glob('risk_review_*.json'))
        if not reviews or not (OUT/'layouts').exists():
            self.skipTest('local reviewed episodes required')
        previous = OUT/'recurrence_review.json'
        for p in reviews:
            item = read(p)
            self.assertEqual(sha(previous),item['previous_sha256'])
            for name,h in item['anchors'].items():
                self.assertEqual(sha(OUT/name),h)
            key = item['quarantine']['layout']
            score = read(OUT/'layouts'/key/'result.json')
            self.assertEqual(decision(OUT,key,score)['status'],'MECHANISM_INVALID')
            with self.assertRaises(ContractError):
                decision(OUT,key,score | dict(mechanism_gate=score['mechanism_gate'] | dict(extra=True)))
            previous=p

    def test_exhaustion_and_gap(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            launch = root/'layouts/k/attempts/01/launch.json'
            cfg = dict(max_godot_episodes=1,max_depthmap_calls=0,population=8,max_independent_layouts=9)
            write(launch,dict(number=1))
            self.assertEqual(budget(root,cfg)['godot'],1)
            with self.assertRaises(ContractError):
                budget(root,cfg | dict(max_godot_episodes=0))
            write(launch,dict(number=2))
            with self.assertRaises(ContractError):
                budget(root,cfg)

    def test_recurrence_stops_and_quarantine_never_selected(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            cert = root/'layouts/k/result_certificate.json'
            write(cert, {})
            gate = dict(layout='k',passed=False)
            write(root/'resume_protocol.json',dict(quarantine=dict(layout='k',certificate=sha(cert),
                                                                  gate_digest=digest(gate))))
            result = dict(status='ERROR',mechanism_gate=gate,scores=None)
            r = decision(root,'k',result)
            self.assertEqual((select([r],8),pareto([r]),sampling_pool([r])),([],[],[]))
            with self.assertRaises(ContractError):
                decision(root,'different',result)
            with self.assertRaises(ContractError):
                decision(root,'k',result | dict(mechanism_gate=gate | dict(other=True)))
            write(cert, {'changed':True})
            with self.assertRaises(ContractError):
                decision(root,'k',result)

    def test_archived_cache(self):
        from .phase73_run import OUT
        if not (OUT/'resume_protocol.json').is_file() or not (OUT/'layouts').exists():
            self.skipTest('local raw evidence required')
        key = read(OUT/'resume_protocol.json')['quarantine']['layout']
        folder = OUT/'layouts'/key
        protocol = read(folder/'evaluation_protocol.json')
        result = certified(folder,protocol)
        self.assertEqual(decision(OUT,key,result)['status'],'MECHANISM_INVALID')
        with self.assertRaises(ContractError):
            certified(folder,protocol | dict(pairs=[]))

