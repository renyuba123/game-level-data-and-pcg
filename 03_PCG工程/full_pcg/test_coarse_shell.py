import unittest
from collections import Counter

from shapely.geometry import box

from .coarse_audit import CFG, OUT
from .coarse_schedule import ledger
from .coarse_shell import immigrant, region_mask, splice
from .common import read
from .shell_genome_v2 import realize


class CoarseGeometryTests(unittest.TestCase):
    def test_seam_joins_two_regions_without_moving_opposite_room(self):
        cells = {"hall":box(-1,0,1,2),"east_end":box(1,0,4,2)}
        selected = {"hall":box(-3,0,0,2)}
        output = splice(cells,selected,region_mask(0,"west"))
        self.assertTrue(output["hall"].equals(box(-3,0,1,2)))
        self.assertTrue(output["east_end"].equals_exact(cells["east_end"],0))

    def test_random_immigrant_has_no_parent(self):
        # Reuse the same historical initial seed. No new independent reference layout.
        g,p,origin = immigrant(6)
        self.assertIsNone(origin["parent_id"])
        self.assertEqual(realize(g)["package_hash"],p["package_hash"])

    def test_apportionment_at_phase_boundaries_and_short_runs(self):
        phases = read(CFG)["phases"]
        for total in (1,2,3,6,20,31):
            rows = ledger(phases,total,8,72)
            self.assertEqual([r["generation"] for r in rows],list(range(1,total+1)))
            self.assertEqual(rows,ledger(phases,total,8,72))
            for index,phase in enumerate(phases,1):
                names = [s for r in rows if r["phase"]==index for s in r["slots"]]
                counts = Counter(names)
                for s,w in zip(("large","medium","small"),phase["weights"]):
                    self.assertLessEqual(abs(counts[s]-len(names)*w/100),1)
        last = [s for r in ledger(phases,20,8,72) if r["generation"]>12 for s in r["slots"]]
        self.assertGreaterEqual(last.count("large"),6)

    def test_simulated_dispatch_keeps_all_slots(self):
        from .coarse_dispatch import simulate
        pools = read(CFG.with_name("coarse_operator_pools.json"))
        result = simulate(read(CFG),pools)
        self.assertEqual(result["requests"],160)
        self.assertEqual(result["real_evaluations"],0)
        seen = set()
        for row in result["generations"]:
            self.assertEqual(sum(row["dispatched"].values()),8)
            for slot in row["slots"]:
                self.assertIn(slot["operator"],pools[slot["scale"]])
                self.assertNotIn(slot["key"],seen)
                seen.add(slot["key"])

    def test_bad_stage_spec_rejected(self):
        for phases in ([],[{"end":0,"weights":[60,30,10]}],[{"end":2,"weights":[60,30,11]}]):
            with self.assertRaises(ValueError):
                ledger(phases,20,8,7)

    @unittest.skipUnless((OUT/"summary.json").exists(),"requires completed local matrix")
    def test_full_budget_and_parent_chains(self):
        data = read(OUT/"summary.json")
        rows = {r["id"]:r for r in data["entries"]}
        self.assertEqual(len(rows),356)
        for r in rows.values():
            self.assertLessEqual(r["attempts"],8)
            if r["status"]=="valid":
                self.assertTrue(r["layout_hash"])
                if "_chain" in str(r["parent_id"]):
                    self.assertEqual(rows[r["parent_id"]]["status"],"valid")
                if r["operator"] in ("local","wing_regeneration"):
                    self.assertAlmostEqual(r["shell_iou"],1,places=6)
