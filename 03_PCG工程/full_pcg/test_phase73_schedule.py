from collections import Counter
import unittest

from .common import ROOT, read
from .phase73_schedule import schedules
from .phase73_smoke import OUT


class ScheduleTest(unittest.TestCase):
    def test_three_generations_share_exact_mix(self):
        config = read(ROOT / "configs/phase73_search.json")
        result = schedules(config)
        self.assertEqual(result, schedules(config))
        self.assertEqual([len(r) for r in result["A"]], [8, 8, 8])
        self.assertEqual(Counter(s for row in result["B"] for s in row),
                         Counter(s for row in result["C"] for s in row))
        for row, scale in zip(result["C"], ("large", "medium", "small")):
            self.assertEqual(Counter(row).most_common(1)[0][0], scale)

    def test_twenty_generation_quota(self):
        config = read(ROOT / "configs/phase73_search.json")
        config["generations"] = 20
        result = schedules(config)
        self.assertEqual(Counter(s for row in result["B"] for s in row),
                         Counter(s for row in result["C"] for s in row))

    @unittest.skipUnless((OUT / "C/generation_03.json").exists(), "requires completed isolated smoke")
    def test_archived_smoke_keeps_real_lineage_and_is_synthetic(self):
        runs = {arm: [read(OUT / arm / f"generation_{g:02}.json") for g in range(4)]
                for arm in ("A", "B", "C")}
        self.assertEqual(runs["A"][0]["requests"], runs["B"][0]["requests"])
        self.assertEqual(runs["B"][0]["requests"], runs["C"][0]["requests"])
        for arm, generations in runs.items():
            known = {r["id"] for r in generations[0]["requests"]}
            for generation in generations[1:]:
                self.assertTrue(generation["synthetic"])
                self.assertEqual(len(generation["requests"]), 8)
                for row in generation["requests"]:
                    self.assertIn(row["parents"][0], known)
                    self.assertLessEqual(row["detail"]["attempts"], 8)
                known.update(r["id"] for r in generation["requests"])
                self.assertTrue(set(generation["survivors"]) <= known)
