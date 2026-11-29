"""Tests for the tactical exploration descriptor and fallback."""

from random import Random
import unittest

from full_pcg.single_parent.sampling import fresh_front_parent
from full_pcg.single_parent.tactical_sampling import classify, sample_parent, transfer_time


class TacticalSamplingTest(unittest.TestCase):
    def test_descriptor_uses_first_large_boss_hit_in_event_order(self):
        events = [
            {"kind": "pickup_end", "step": 1, "t": 0.1, "sequence": 0},
            {"kind": "hit", "step": 2, "t": 0.2, "sequence": 1, "data": {"target": "stalker"}},
            {"kind": "hit", "step": 3, "t": 0.3, "sequence": 2, "data": {"target": "large_boss"}},
        ]
        frames = [{"p": point} for point in ((0, 0), (1, 0), (2, 0))]
        self.assertAlmostEqual(transfer_time({"events": events, "frames": frames}), 0.2)
        self.assertIsNone(transfer_time({"events": events, "frames": frames[:1] * 3}))
        self.assertIsNone(transfer_time({"events": events[:2], "frames": frames}))

    def test_class_requires_agreement_between_perturbation_subsets(self):
        self.assertEqual(classify([[3] * 6, [4] * 6])["class"], "high_transfer")
        self.assertEqual(classify([[9, 12] + [None] * 4, [None] * 6])["class"], "low_transfer")
        self.assertIsNone(classify([[3] * 6, [None] * 6])["class"])
        self.assertIsNone(classify([[3] * 4 + [None] * 2, [3] * 6])["class"])

    def test_sampling_prioritizes_less_used_class_and_preserves_fallback(self):
        high = {"id": "high", "weight": 1.0}
        low = {"id": "low", "weight": 1.0}
        routine = {"id": "middle", "weight": 1.0}
        hist = {entry["id"]: entry for entry in (high, low, routine)}
        hist["previous"] = {"tactical_explore": {"chosen_class": "high_transfer"}}
        profiles = {"high": "high_transfer", "low": "low_transfer", "middle": None}

        def find_profile(row):
            return {"class": profiles[row["id"]]}

        result, detail = sample_parent(routine, [high, low], find_profile, hist, Random(7))
        self.assertEqual(result["id"], "low")
        self.assertEqual(detail["original_parent"], "middle")
        self.assertEqual(detail["chosen_class"], "low_transfer")
        result, detail = sample_parent(routine, [routine], find_profile, hist, Random(7))
        self.assertEqual(result, routine)
        self.assertEqual(detail["fallback"], "no_stable_class")

    def test_fresh_front_only_prefers_unused_preceding_nondominated_parent(self):
        routine = {"id": "single-2-01", "rank": 2, "prior_requests": 0, "weight": 10}
        older = routine | {"id": "single-1-01", "rank": 1}
        used = routine | {"id": "single-2-02", "rank": 1, "prior_requests": 1}
        unused = used | {"id": "single-2-03", "prior_requests": 0}
        chosen, meta = fresh_front_parent(routine, [routine, older, used, unused], 3, Random(7))
        self.assertEqual(chosen["id"], unused["id"])
        self.assertEqual((meta["fresh_front_count"], meta["unused_count"]), (2, 1))
        chosen, meta = fresh_front_parent(routine, [routine, older], 3, Random(7))
        self.assertEqual(chosen, routine)
        self.assertEqual(meta["fallback"], "no_new_front_parent")


if __name__ == "__main__":
    unittest.main()
