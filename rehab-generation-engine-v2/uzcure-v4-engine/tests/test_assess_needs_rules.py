"""ASSESS needs completeness rules (2026-12-03): measured on DrMaruf's 4 cases x 3 runs (gold checklist
~/medisina/tools/eval/drmaruf_gold.py): coverage 91.7% -> 98.6%, domains always missed 4 -> 0, C6 tetraplegia coded
as paraplegia 3/6 -> 0/6, same cost. These tests keep the rules in the prompt the model actually receives."""
import unittest

from uzcure_v4 import engine


class AssessNeedsRules(unittest.TestCase):
    def test_rules_are_part_of_the_assess_system_prompt(self):
        self.assertIn(engine.ASSESS_NEEDS_RULES, engine.ASSESS_SYS)

    def test_every_domain_is_named_once_in_order(self):
        r = engine.ASSESS_NEEDS_RULES
        keys = ["sitting balance", "transfers", "standing balance", "walking/gait", "stairs", "upper-limb",
                "lower-limb", "spasticity", "neglect", "activities of daily living", "endurance"]
        pos = [r.find(k) for k in keys]
        self.assertTrue(all(p >= 0 for p in pos), dict(zip(keys, pos)))
        self.assertEqual(pos, sorted(pos))

    def test_unsafe_functions_are_still_needs_and_timing_is_a_care_need(self):
        r = engine.ASSESS_NEEDS_RULES
        self.assertIn("is STILL listed as a need", r)
        self.assertIn("medication_management", r)
        self.assertIn("never paraplegia", r)


if __name__ == "__main__":
    unittest.main()


class CervicalCordIsNotParaplegia(unittest.TestCase):
    def fact(self, text, kind="diagnosis", status="present"):
        return {"text_en": text, "source_quote": text, "kind": kind, "status": status}

    def test_cervical_levels_and_tetraplegia_are_recognised(self):
        for t in ("C5-C6 traumatic spinal cord injury, C6 neurological level, AIS C",
                  "Incomplete tetraplegia", "Cervical spinal cord injury 11 weeks ago", "C6 AIS C cord injury"):
            self.assertTrue(engine.cervical_cord_injury({"facts": [self.fact(t)]}), t)

    def test_thoracic_injury_absent_finding_and_bone_only_do_not_count(self):
        for f in (self.fact("T10 complete spinal cord injury"), self.fact("Tetraplegia", status="absent"),
                  self.fact("C5 vertebral body burst fracture without neurological deficit")):
            self.assertEqual(engine.cervical_cord_injury({"facts": [f]}), "", f)
