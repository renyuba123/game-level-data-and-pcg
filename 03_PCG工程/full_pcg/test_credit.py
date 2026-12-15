"""Exercise the measured operator credit without running a new battle."""

import unittest

from full_pcg.single_parent.credit import assign_gain, slots, weights, workspace_gain


def row(identity, score, **extra):
    return {"id":identity, "layout_hash":identity,
            "status":"COMPLETE_DRAFT", "scores":dict.fromkeys("SFPD", score)} | extra


class RegionalCreditTest(unittest.TestCase):
    def test_same_focused_budget_and_original_reference_slots(self):
        spec = {"population":8, "optimizer_seed":177}
        focus = {0, 1, 2, 3, 4, 6}
        result = slots(spec, 2, focus, {3})
        self.assertEqual(len(result), 2)
        self.assertLessEqual(result, focus - {3})
        self.assertEqual(result, slots(spec, 2, focus, {3}))

    def test_gain_requires_a_real_complete_front_improvement(self):
        self.assertAlmostEqual(workspace_gain([[.5] * 4], row("small", 40)), 0)
        self.assertAlmostEqual(workspace_gain([[.5] * 4], row("better", 60)), .6**4 - .5**4)
        self.assertEqual(workspace_gain([[.5] * 4], row("uncertain", 99, status="UNCERTAIN")), 0)

    def test_credit_is_for_real_edit_and_uses_past_generation_front(self):
        spec = {"operator_credit":{"regions":{"left_inner":{"bounded_mean":.002},"east_high":{"bounded_mean":.001}}}}
        history = {"g0":row("g0", 70)}
        proposal = row("child", 99, operator_credit={"fallback":"no_valid_regional_rewrite",
                       "ordered_regions":["left_inner","east_high"], "chosen_region":None})
        assign_gain(history, [proposal])
        self.assertEqual(proposal["operator_credit"]["gain"], 0)
        changed = weights(spec, history | {"child":proposal})
        self.assertLess(changed["left_inner"], .002)

    def test_legal_child_credits_its_actual_region_not_rejected_region(self):
        spec = {"operator_credit":{"regions":{"left_inner":{"bounded_mean":.002},"east_high":{"bounded_mean":.001}}}}
        history = {"g0":row("g0", 70)}
        proposal = row("child", 82, operator_credit={"fallback":None,
                       "ordered_regions":["left_inner","east_high"], "chosen_region":"east_high"})
        assign_gain(history, [proposal])
        stats = weights(spec, history | {"child":proposal})
        self.assertEqual(stats["left_inner"], .002)
        self.assertGreater(stats["east_high"], .001)

if __name__ == "__main__":
    unittest.main()
