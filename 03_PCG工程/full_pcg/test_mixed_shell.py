import json
import unittest

from shapely.geometry import shape

from .mixed_shell import pair, projection, propose
from .shell_genome_v2 import initialize, realize


class MixedShellTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root,cls.packet = initialize(177)

    def test_local_uses_the_current_envelope_and_keeps_other_portals(self):
        parent,base,report = propose(self.root,self.packet,"wing_resize","mixed-test-wing")
        self.assertIsNotNone(base,report)
        child,packet,receipt = propose(parent,base,"shift_opening","mixed-test-opening")
        self.assertIsNotNone(packet,receipt)
        self.assertEqual(child["macro"],parent["macro"])
        self.assertEqual(child["meso"],parent["meso"])
        self.assertTrue(shape(packet["layout"]["floor"]).equals(shape(base["layout"]["floor"])))
        self.assertNotEqual(receipt["parent_genome"],receipt["child_genome"])
        old = {p["id"]:p for p in base["layout"]["portals"]}
        new = {p["id"]:p for p in packet["layout"]["portals"]}
        self.assertEqual(set(old),set(new))
        self.assertEqual(set(receipt["moved_or_remapped_portals"]),
                         {k for k,p in new.items() if pair(p)==tuple(receipt["operation"][1:])})
        later,outcome,proof = propose(child,packet,"envelope_reshape","mixed-test-after-local")
        self.assertIsNotNone(outcome,proof)
        self.assertEqual(projection(later)["opening_shifts"],projection(child)["opening_shifts"])
        self.assertEqual(realize(json.loads(json.dumps(later)))["package_hash"],outcome["package_hash"])

    def test_mixed_repair_cap_is_bounded(self):
        with self.assertRaisesRegex(ValueError,"invalid_repair_budget"):
            propose(self.root,self.packet,"local","invalid",9)
