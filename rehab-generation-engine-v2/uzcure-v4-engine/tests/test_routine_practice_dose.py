"""A task the registry records only as routine wording may be prescribed in that form (2026-12-03)."""
import unittest

from uzcure_v4.engine import routine_practice_dose

DRESSING = {"exercise_id": "ADL_DRESSING_001", "default_reps": "during daily routine",
            "dosage_ranges": {"frequency": "daily", "reps": "during daily routine", "sets": 1}}
STRENGTH = {"exercise_id": "STR_001", "default_reps": "10-15", "dosage_ranges": {"reps": "10-15", "sets": 3}}
MIXED = {"exercise_id": "MIX_001", "default_reps": "as tolerated", "dosage_ranges": {"reps": "8-12"}}
EMPTY = {"exercise_id": "NONE_001"}


def ex(**k):
    base = {"sets": None, "reps": None, "duration_minutes": None, "duration_seconds": None, "hold_seconds": None,
            "cadence_form": "continuous", "note": "Each morning while dressing, with the caregiver present."}
    return {**base, **k}


class RoutinePracticeDose(unittest.TestCase):
    def test_routine_row_accepts_routine_form(self):
        self.assertTrue(routine_practice_dose(DRESSING, ex()))
        self.assertTrue(routine_practice_dose(DRESSING, ex(cadence_form="as_needed")))

    def test_needs_a_note_and_a_routine_cadence(self):
        self.assertFalse(routine_practice_dose(DRESSING, ex(note="")))
        self.assertFalse(routine_practice_dose(DRESSING, ex(cadence_form="weekly")))
        self.assertFalse(routine_practice_dose(DRESSING, ex(cadence_form=None)))

    def test_a_row_with_any_number_still_requires_a_number(self):
        self.assertFalse(routine_practice_dose(STRENGTH, ex()))
        self.assertFalse(routine_practice_dose(MIXED, ex()))
        self.assertFalse(routine_practice_dose(EMPTY, ex()))

    def test_a_partial_number_is_not_routine_form(self):
        self.assertFalse(routine_practice_dose(DRESSING, ex(sets=1)))


if __name__ == "__main__":
    unittest.main()
