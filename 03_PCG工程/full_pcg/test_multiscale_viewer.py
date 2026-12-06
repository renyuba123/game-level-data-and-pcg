import unittest

from shapely.geometry import box, mapping

from full_pcg.viewer.multiscale_archive import MultiscaleArchive, file_hash, read_battle
from full_pcg.viewer.multiscale_maps import plan_diff


class PlanDiffTest(unittest.TestCase):
    def test_uses_actual_geometry_instead_of_point_order_and_door_ids(self):
        floor = box(0,0,4,5)
        p = dict(id="old", a="a", b="b", kind="normal", segment=[[2,1],[2,2]])
        a = dict(id="a", polygon=list(box(0,0,2,5).exterior.coords))
        b = dict(id="b", polygon=list(box(2,0,4,5).exterior.coords))
        before = dict(floor=mapping(floor), walls=mapping(box(1.9,0,2.1,5)), rooms=[a,b],portals=[p])
        same_port = p | {"id":"renumbered","segment":list(reversed(p["segment"]))}
        after = before | {"floor":mapping(box(0,0,5,4)), "rooms":[a | {"polygon":list(reversed(a["polygon"]))}],
                          "portals":[same_port], "walls":mapping(box(2.9,0,3.1,4))}
        diff = plan_diff(before, after)
        self.assertEqual(diff.unchanged, ["a"])
        self.assertEqual(diff.removed, ["b"])
        self.assertAlmostEqual(diff.patches["new_floor"].area, 4)
        self.assertAlmostEqual(diff.patches["old_floor"].area, 4)
        self.assertGreater(diff.patches["new_wall"].area, 0)
        self.assertEqual(diff.doors, {"old_portal":[], "new_portal":[]})
        diff = plan_diff(before, after | {"portals":[same_port | {"kind":"break"}]})
        self.assertEqual(len(diff.doors["new_portal"]), 1)


class ArchiveTest(unittest.TestCase):
    archive = MultiscaleArchive()

    @unittest.skipUnless((archive.geometry/"requests").is_dir(), "full local archive required")
    def test_all_geometry_requests_have_their_original_status_and_layout(self):
        rows = self.archive.catalog()
        self.assertEqual(len(rows), 600)
        self.assertEqual(len({row["parent_id"] for row in rows}), 10)
        layouts = [self.archive.request(row).get("layout") for row in rows]
        self.assertEqual(sum(bool(layout) for layout in layouts), 556)

    @unittest.skipUnless((archive.geometry/"parents").is_dir(), "full local archive required")
    def test_all_chains_and_direct_parent_receipts(self):
        chains, layouts, roots = self.archive.chains()
        self.assertEqual(len(chains),16)
        self.assertEqual(len(roots),2)
        for (root, _), rows in chains.items():
            last = root
            for row in rows:
                if row["status"]=="valid":
                    self.assertEqual(row["parent_id"],last)
                    self.assertEqual(layouts[row["id"]]["layout_hash"],row["layout_hash"])
                last = row["id"]

    @unittest.skipUnless((archive.trial/"attempts").is_dir(), "full local archive required")
    def test_nav4_trials_and_reused_space_and_battle(self):
        data, protocol = self.archive.comparison()
        index = self.archive.battle_index()
        self.assertEqual(len(data["nodes"]),10)
        for n in data["nodes"]:
            self.assertEqual(self.archive.trial_layout(n)["layout_hash"],n["layout_hash"])
            self.assertEqual(len(n["episodes"]),12)
            for episode in n["episodes"]:
                path, _, expected, _ = index[episode["id"]]
                self.assertTrue(path.is_file())
                self.assertEqual(expected, episode["sha256"])
        nodes = {n["id"]:n for n in data["nodes"]}
        for name in ("root-07.1", "root-07.1-B"):
            n = nodes[name]
            grid = self.archive.space(protocol,n,"all_open")
            self.assertEqual(grid.spacing_m,.4)
            receipt = index[f"{name}/output_2"]
            raw, stats = read_battle(*receipt,n["layout_hash"])
            self.assertEqual(file_hash(receipt[0]),receipt[2])
            self.assertEqual(raw["result"],stats["result"])
