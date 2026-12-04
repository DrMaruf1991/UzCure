"""f20 (2026-11-22): the registry instruction told the patient to sit, the note ordered bed practice for a patient whose
oxygen falls when seated; VERIFY passed it. Code names the position difference to VERIFY (a pointer, never a verdict)."""
import unittest

from uzcure_v4 import engine as E


class PositionCheck(unittest.TestCase):
    def test_sitting_instruction_with_bed_note_is_pointed_out(self):
        pc = E.position_check("Sit in the supported position taught and draw the light resistance toward your body.",
                              "Initially have the therapist check band placement before independent bed practice.", None)
        self.assertEqual(pc, "registry instruction names sitting; the note/adaptation names lying")

    def test_same_position_is_silent(self):
        self.assertIsNone(E.position_check("Lie on your back with knees bent.", "Practise in bed after lunch.", None))

    def test_no_position_in_either_text_is_silent(self):
        self.assertIsNone(E.position_check("Squeeze the ball for 5 seconds.", "Use the left hand.", None))
        self.assertIsNone(E.position_check("Stand at the counter.", "Three times a day.", None))

    def test_sit_to_stand_is_not_a_standing_or_sitting_claim_on_its_own(self):
        self.assertEqual(E.body_positions("Practise sit-to-stand from a firm chair, then stand-to-sit slowly"), set())
        self.assertEqual(E.body_positions("Sit down, then stand up"), {"sitting", "standing"})

    def test_adaptation_counts(self):
        self.assertIsNotNone(E.position_check("Stand holding the rail.", "", "Do it seated instead."))

    def test_verify_item_carries_the_pointer_and_the_rule_reads_it(self):
        import inspect
        self.assertIn('"position_check"', inspect.getsource(E.items_for_verify))
        self.assertIn("position_check, when present", inspect.getsource(E))


if __name__ == "__main__":
    unittest.main()
