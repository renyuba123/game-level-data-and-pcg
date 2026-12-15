from copy import deepcopy
import json
import unittest

from shapely.affinity import rotate, translate
from shapely.geometry import Polygon, box, shape

from .common import digest
from .multiscale_audit import same_rigid_shape
from .multiscale_operators import mutate_geometry
from .shell_genome import initial, realize as realize_v1
from .shell_genome_v2 import migrate, realize
from .shell_openings import inherited_openings


class VersionedShellTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.legacy = initial(177)
        cls.genome, cls.base = migrate(cls.legacy)

    def test_migration_rebuilds_exact_v1_packet_from_json(self):
        self.assertEqual(self.base["package_hash"], realize_v1(self.legacy)["package_hash"])
        self.assertEqual(self.base, realize(json.loads(json.dumps(self.genome))))
        edited = json.loads(json.dumps(self.genome))
        edited["macro"]["envelope"][0][0] += .1
        with self.assertRaisesRegex(ValueError, "edited_v2_cannot_use_legacy_receipt"):
            realize(edited)

    def test_macro_mutation_and_second_operator_rebuild_from_explicit_genes(self):
        g,p,receipt = mutate_geometry(self.genome,self.base,"wing_resize","test-v2-wing")
        self.assertIsNotNone(p,receipt)
        self.assertNotIn("legacy_receipt",g)
        self.assertEqual(g["origin"],self.genome["origin"])
        self.assertTrue(set(receipt["unchanged_rooms"]))
        self.assertGreaterEqual(receipt["shell_symmetric_difference_m2"],.1)
        self.assertEqual(p["package_hash"],realize(json.loads(json.dumps(g)))["package_hash"])
        changed_seed = deepcopy(g)
        changed_seed["origin"]["seed"] += 1
        a,b = realize(changed_seed)["layout"],p["layout"]
        self.assertEqual([a[k] for k in ("floor","walls","rooms","portals","obstacles","supplies")],
                         [b[k] for k in ("floor","walls","rooms","portals","obstacles","supplies")])
        g2,p2,receipt2 = mutate_geometry(g,p,"envelope_reshape","test-v2-profile")
        self.assertIsNotNone(p2,receipt2)
        self.assertEqual(receipt2["parent_genome"],digest(g))
        self.assertEqual(g2["macro"]["wing_offsets_m"],g["macro"]["wing_offsets_m"])
        self.assertNotEqual(shape(p["layout"]["floor"]),shape(p2["layout"]["floor"]))
        self.assertEqual(p2["package_hash"],realize(g2)["package_hash"])

    def test_rigid_translation_and_rotation_are_not_shape_changes(self):
        polygon = Polygon([(0,0),(5,0),(5,2),(2,2),(2,3),(0,3)])
        self.assertTrue(same_rigid_shape(polygon,translate(rotate(polygon,37),3,-8)))
        trimmed = polygon.difference(Polygon([(5,0),(5,.5),(4.5,0)]))
        self.assertFalse(same_rigid_shape(polygon,trimmed))

    def test_opening_is_bound_to_the_shared_wall_and_keeps_window_type(self):
        cells = {"a":box(0,0,3,4),"b":box(3,0,7,4)}
        shell = box(0,0,7,4)
        p = dict(id="w",a="a",b="b",kind="window",width=1.48,center=[3,2],tangent=[0,1])
        _,ports,graph = inherited_openings(cells,shell,[p])
        self.assertEqual(ports[0]["kind"],"window")
        self.assertTrue(graph.has_edge("a","b"))
        with self.assertRaisesRegex(ValueError, "inherited_opening_does_not_fit"):
            inherited_openings(cells,shell,[p | {"center":[2.9,2]}])
