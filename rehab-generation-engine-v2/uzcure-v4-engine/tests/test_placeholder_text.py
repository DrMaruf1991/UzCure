"""Production 2026-11-23: recommended_foods[0].examples = "not_applicable" became presented text; its translation
was held and approval was blocked. A 'no value' word in an optional diet text is blanked before CHECK."""
import unittest

from uzcure_v4 import engine as E


class PlaceholderText(unittest.TestCase):
    def test_not_applicable_examples_become_empty(self):
        plan = {"diet_plan": {"recommended_foods": [{"category": "Vegetables", "examples": "not_applicable", "purpose": "N/A"}],
                              "foods_to_avoid": [{"category": "Sugary drinks", "examples": "soda, juice", "reason": " none "}]}}
        blanked = E.blank_placeholders(plan)
        self.assertEqual(plan["diet_plan"]["recommended_foods"][0]["examples"], "")
        self.assertEqual(plan["diet_plan"]["recommended_foods"][0]["purpose"], "")
        self.assertEqual(plan["diet_plan"]["foods_to_avoid"][0]["examples"], "soda, juice")
        self.assertEqual(plan["diet_plan"]["foods_to_avoid"][0]["reason"], "")
        self.assertEqual(sorted(blanked), ["da0.reason", "df0.examples", "df0.purpose"])

    def test_real_text_is_untouched(self):
        plan = {"diet_plan": {"recommended_foods": [{"category": "x", "examples": "Not applicable to dialysis days; lentils", "purpose": "y"}]}}
        E.blank_placeholders(plan)
        self.assertEqual(plan["diet_plan"]["recommended_foods"][0]["examples"], "Not applicable to dialysis days; lentils")

    def test_check_runs_it(self):
        import inspect
        self.assertIn("blank_placeholders(plan)", inspect.getsource(E.check))


if __name__ == "__main__":
    unittest.main()
