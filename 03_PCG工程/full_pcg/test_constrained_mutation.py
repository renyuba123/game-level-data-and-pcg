"""Regression checks on the frozen geometry records. No extra mutation slots."""
from collections import Counter
import gzip
import json
import unittest
from unittest.mock import patch

from shapely.geometry import box

from .common import read
from .constrained_audit import OPS, OUT
from .constrained_regions import carve, pocket_options
from .constrained_shell import propose
from .shell_layout import corner_l, unequal_pair


class ConstraintTests(unittest.TestCase):
    def test_small_bay_has_no_legal_pocket(self):
        self.assertFalse(pocket_options(box(0, 0, 2, 2), "left_inner", "left_low"))

    def test_corner_interval_endpoints_preserve_return_and_size_hierarchy(self):
        bay = box(1, 2, 10, 10)
        options = pocket_options(bay, "left_inner", "left_low")
        self.assertTrue(options)
        for lo, hi, low, high, right, top in options:
            for w, h in ((lo, low), (hi, high)):
                a, b = carve(bay, w, h, right, top)
                self.assertTrue(corner_l(a, b))
                self.assertTrue(unequal_pair("left_inner", a, "left_low", b))
                self.assertTrue(a.union(b).equals(bay))

    def test_spent_directions_do_not_start_geometry(self):
        with patch("full_pcg.constrained_shell.shell_and_cells", return_value=(None, {})), \
             patch("full_pcg.constrained_shell.regional") as mutate:
            g, p, d = propose({}, {"layout": {}}, OPS[0], "exhausted", {}, set(), {"west", "east"})
        mutate.assert_not_called()
        self.assertEqual((g, p, d["status"], d["trials"]), (None, None, "unavailable", []))


@unittest.skipUnless((OUT / "receipts.json.gz").exists(), "requires paired archive")
class AuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.registration = read(OUT / "registration.json")
        cls.rows = read(OUT / "pairs.json")
        with gzip.open(OUT / "receipts.json.gz", "rt", encoding="utf8") as stream:
            cls.records = json.load(stream)["records"]

    def test_same_parent_operator_slots_and_chains(self):
        cells = Counter((r["root"], r["operator"]) for r in self.rows if "_chain" not in r["id"])
        self.assertEqual(cells, Counter({(k, op): 10 for k in self.registration["parents"] for op in OPS}))
        chains = [r for r in self.rows if "_chain" in r["id"]]
        self.assertEqual(len(chains), 56)
        for r in chains:
            if r["status"] != "blocked_dependency":
                prefix, step = r["id"].rsplit("_", 1)
                self.assertEqual(r["parent_id"], prefix + "_" + str(int(step)-1) if int(step) else r["root"])

    def test_macro_threshold_and_regeneration_scope(self):
        for r in self.rows:
            if not r["legal"]:
                continue
            detail = self.records[r["id"]]["detail"]
            m = detail["metrics"]
            if r["operator"] in OPS[:2]:
                self.assertTrue(m["rigid_shape_changed"])
                self.assertTrue(m["xor_fraction"] >= self.registration["xor_floor"] or
                                m["aligned_xor"] >= self.registration["aligned_floor"])
            else:
                self.assertAlmostEqual(m["shell_iou"], 1, places=6)
            if r["operator"] == OPS[2]:
                changed = set(detail["mutation"]["changed_rooms"])
                wing = detail["trials"][-1]["wing"]
                if wing == "west":
                    self.assertTrue({"left_core", "left_inner"} <= changed)
                    self.assertFalse(any(k.startswith("east") for k in changed))
                else:
                    self.assertIn("east_high", changed)
                    self.assertTrue(any(k.startswith("east_end") for k in changed))

    def test_archive_deduplication_includes_historical_and_cross_parent_shapes(self):
        seen = set(self.registration["historical_signatures"])
        for r in self.rows:
            self.assertLessEqual(r["attempts"], 8)
            if r["legal"]:
                self.assertEqual(r["status"], "duplicate" if r["signature"] in seen else "valid")
                seen.add(r["signature"])
            elif r["status"] == "unavailable":
                self.assertEqual(r["attempts"], 0)
