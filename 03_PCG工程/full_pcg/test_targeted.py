"""Verify targeted allocation and Portal semantics before the bounded live trial."""

from random import Random
import unittest
from unittest.mock import patch

from full_pcg.common import ROOT, read
from full_pcg.single_parent.sampling import focused_slots
from full_pcg.single_parent.targeted import _portal_time, _state, find_hotspots, modes, targeted_edit


class TargetedTest(unittest.TestCase):
    def test_quotas_preserve_original_focused_slots(self):
        for size in (8, 32):
            spec = {"optimizer_seed": 177, "population": size}
            for generation in range(1, 8):
                focus = focused_slots(spec, generation)
                selected = modes(spec, generation, focus)
                self.assertLessEqual(set(selected), focus)
                self.assertEqual(len(focus), size * 3 // 4)
                self.assertEqual(list(selected.values()).count("local"), size // 4)
                self.assertEqual(list(selected.values()).count("regional"), size // 4)
                self.assertEqual(selected, modes(spec, generation, set(reversed(sorted(focus)))))

    def test_revision_returns_original_proposal_when_evidence_is_missing(self):
        base = {"layout":{"rooms":[]}}
        expected = {"checks":3, "operations":[{"operation":["original"]}]}
        packet = {"layout":{"rooms":[], "layout_hash":"unchanged-baseline-child"}}
        spec = {"targeting":"evidence_v2", "max_repairs":8}
        with patch("full_pcg.single_parent.targeted.edit", return_value=(expected.copy(), packet)) as original:
            row, realized = targeted_edit({}, base, Random(4), spec, "local",
                                          {"hotspots":[], "winning_guards":[]}, "test")
        original.assert_called_once()
        self.assertIs(realized, packet)
        self.assertEqual(row["checks"], expected["checks"])
        self.assertEqual(row["operations"], expected["operations"])
        self.assertEqual(row["targeting"]["fallback"], "no_actionable_repeated_evidence")
        self.assertEqual(row["targeting"]["original_layout"], packet["layout"]["layout_hash"])

    def test_portal_time_is_specific_to_role_and_state(self):
        spec = read(ROOT / "configs/shell_pilot_v1.json")
        packet = {"window": {"duration_s": .73}}
        self.assertEqual(_portal_time("window", "player", False, 1, packet, spec), .73)
        self.assertIsNone(_portal_time("window", "boss", False, 1, packet, spec))
        self.assertIsNone(_portal_time("break", "player", False, 1, packet, spec))
        self.assertLess(_portal_time("break", "boss", True, 1, packet, spec),
                        _portal_time("break", "boss", False, 1, packet, spec))

    def test_open_state_uses_geometry_even_when_ids_are_renumbered(self):
        layout = {"portals": [
            {"id": "gate_0", "a": "b", "b": "a", "center": [1, 1], "kind": "through"},
            {"id": "gate_7", "a": "b", "b": "a", "center": [3, 1], "kind": "through"},
        ]}
        self.assertEqual(_state(layout, {"opened": [[["a", "b"], "through", [2.9, 1.2]]]}),
                         frozenset({"gate_7"}))

    def test_only_distinct_failed_episodes_support_a_hotspot(self):
        layout = {"rooms": [{"id": "a", "polygon": [[0, 0], [2, 0], [2, 2], [0, 2]]}],
                  "portals": [{"id": "gate_0", "a": "a", "b": "b", "center": [2, 1]}],
                  "supplies": [{"id": "supply_0", "room_id": "a", "position": [1, 1]}]}
        frame = {"p": [1.5, 1.5], "b": [3, 1.5], "opened": [], "loaded": 4, "reserve": 8}
        episode = {"result": "death", "physics_hz": 60, "case_id": "supply_0", "frames": [frame],
                   "combat": {"weapon": {"range_m": 15}},
                   "events": [{"kind": "pickup_end", "step": 1, "data": {"id": "supply_0"}}]}
        self.assertEqual(find_hotspots({"layout": layout}, [episode], 1.5), [])
        groups = find_hotspots({"layout": layout}, [episode, episode | {"case_id": "supply_1"}], 1.5)
        self.assertEqual(len(groups), 1)
        self.assertEqual((groups[0]["problem"], groups[0]["room"], groups[0]["portal"]),
                         ("pickup_exit", "a", "gate_0"))
        self.assertEqual(groups[0]["samples"][0]["p"], [1.0, 1.0])


if __name__ == "__main__":
    unittest.main()
