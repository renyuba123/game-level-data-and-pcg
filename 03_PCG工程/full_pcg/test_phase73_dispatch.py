import unittest
from unittest.mock import patch

from .phase73_dispatch import dispatch


class DispatchTest(unittest.TestCase):
    def test_exhausted_flip_switches_before_generation(self):
        slot = {"scale": "large", "operator": "wing_reorientation", "key": "1"}
        with patch("full_pcg.constrained_shell.applicability", side_effect=[{}, {"west": {}}]), \
             patch("full_pcg.constrained_shell.propose",
                   return_value=(None, None, {"status": "geometry_constraint", "trials": [{}]})) as call:
            _, _, detail = dispatch(slot, {}, {"layout": {}}, {}, set(), {"west", "east"})
        self.assertEqual(call.call_args.args[2], "macro_resampling")
        self.assertEqual(detail["replacement_reason"], "directions_exhausted")
        self.assertEqual(detail["attempts"], 1)

    def test_failed_generation_does_not_trigger_substitution(self):
        slot = {"scale": "large", "operator": "wing_reorientation", "key": "1"}
        with patch("full_pcg.constrained_shell.applicability", return_value={"west": {}}), \
             patch("full_pcg.constrained_shell.propose",
                   return_value=(None, None, {"status": "geometry_constraint", "trials": [{}]})) as call:
            _, _, detail = dispatch(slot, {}, {"layout": {}}, {}, set(), set())
        self.assertEqual(call.call_count, 1)
        self.assertIsNone(detail["replacement_reason"])

    def test_small_geometry_uses_mixed_adapter(self):
        slot = {"scale": "small", "operator": "wing_resize", "key": "1"}
        with patch("full_pcg.mixed_shell.propose",
                   return_value=(None, None, {"attempts": 2})) as call:
            _, _, detail = dispatch(slot, {}, {"layout": {}}, {}, set(), set())
        self.assertEqual(call.call_args.args[2], "wing_resize")
        self.assertEqual(detail["attempts"], 2)

    def test_static_navigation_rejection_consumes_slot(self):
        slot = {"scale": "small", "operator": "wing_resize", "key": "2"}
        with patch("full_pcg.mixed_shell.propose",
                   return_value=({}, {"layout": {}}, {"attempts": 1})) as call, \
             patch("full_pcg.phase73_dispatch.static_package", side_effect=ValueError("blocked")):
            child, result, detail = dispatch(slot, {}, {"layout": {}}, {}, set(), set())
        self.assertEqual(call.call_count, 1)
        self.assertIsNone(child)
        self.assertIsNone(result)
        self.assertEqual(detail["status"], "static_navigation")
        self.assertEqual(detail["attempts"], 1)
