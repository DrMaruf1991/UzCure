"""Medication schedule builder: nothing that the case does not write reaches a patient's reminder."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from uzcure_v4.medication import build_schedule  # noqa: E402

BASE = dict(name_generic_en="x", dose_unit=None, route=None, form=None, doses_per_day=None, dose_periods=[],
            as_needed=False, max_doses_per_day=None, course_days=None, ongoing=True, meal_relationship=None,
            indication_en=None, dose_text_en=None, dose_value=None, frequency_text_en="daily")


def one(quote, **kw):
    rows, review = build_schedule([dict(BASE, id="M1", name_as_written="x", source_quote=quote,
                                        status_in_case=kw.pop("status", "current"), dose_times=kw.pop("times", []), **kw)])
    return (rows[0] if rows else None), review


class Clock(unittest.TestCase):
    def test_clock_must_be_written_whole(self):
        self.assertEqual(one("at 18:00", times=["08:00"])[0]["dose_times"], [])  # 8:00 is not inside 18:00
        self.assertEqual(one("at 18:00", times=["18:00"])[0]["dose_times"], ["18:00"])
        self.assertEqual(one("at 8:00 and 20.00", times=["08:00", "20:00"])[0]["dose_times"], ["08:00", "20:00"])
        self.assertEqual(one("at 18:005", times=["18:00"])[0]["dose_times"], [])


class Dose(unittest.TestCase):
    def test_invented_dose_is_not_scheduled(self):
        row, review = one("varfarin qabul qiladi", dose_text_en="7.5 mg", dose_value=7.5)
        self.assertEqual((row["dose"], row["dose_value"]), ("", None))
        self.assertTrue(any("not written" in r["text"] for r in review))

    def test_written_dose_kept_including_decimal_comma(self):
        row, _ = one("pregabalin 0,5 mg", dose_text_en="0.5 mg", dose_value=0.5)
        self.assertEqual((row["dose"], row["dose_value"]), ("0.5 mg", 0.5))

    def test_missing_fields_go_to_the_doctor(self):
        row, review = one("aspirin", frequency_text_en=None)
        self.assertTrue(row["needs_review"])
        self.assertIn("medication_incomplete", {r["kind"] for r in review})


class Status(unittest.TestCase):
    def test_stopped_is_not_scheduled(self):
        row, review = one("metformin stopped", status="stopped")
        self.assertIsNone(row)
        self.assertEqual(review[0]["kind"], "medication_stopped")

    def test_unclear_is_confirm(self):
        row, review = one("maybe still takes aspirin", status="unclear")
        self.assertEqual(row["status"], "confirm")


if __name__ == "__main__":
    unittest.main()
