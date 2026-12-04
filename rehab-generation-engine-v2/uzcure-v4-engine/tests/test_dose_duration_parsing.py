"""A registry duration is read only from a statement that is, as a whole, one time quantity.

Root (2026-11-29, live probe on ACTION_OBS_001): `time_from_text` searched the text for the first number followed
by a time unit, so 'observe 3 min then practice 2 min' became a whole-exercise duration of 3 minutes. The same
search turned a weekly target, a rest interval, one station of a circuit and one hold of several into a session
total. Every string below is a stored registry value or a spelling variant of one; none is a recommended dose.
"""
import unittest

from uzcure_v4 import engine
from uzcure_v4.dose import (duration_from_text, explicit_default_bounds, normalize_rows, num_range,
                            time_from_text)


def normalized(ranges=None, **columns):
    row = {"exercise_id": "DURATION_PARSE_CASE", "specialty": "test", "dosage_ranges": ranges or {}, **columns}
    return normalize_rows([row])[0]


def dose(ranges=None, **columns):
    return normalized(ranges, **columns)["dose_v1"]


def withheld_texts(d):
    return [(w["field"], w["text"]) for w in d["duration_withheld"]]


# Stored registry `reps` values that name a time quantity inside a longer statement (c14_flagged.json).
PARTIAL_STATEMENTS = (
    # several components
    "observe 3 min then practice 2 min", "30 min aerobic + 20 min strength",
    "20-30 min aerobic + 15-20 min strength", "30 min aerobic + isometric handgrip",
    "10-15 min heat then ROM exercises", "GTN then 20-40 min exercise", "sustained 60s + 30 reps",
    # weekly or accumulated target
    "150 min/week aerobic + 2x strength", "150 min per week moderate", "accumulate 30 min",
    # interval between events, work and rest
    "break every 30 min sitting", "4 min work / 3 min rest", "30 sec work / 60 sec rest",
    "4-6 intervals x 3 min work / 2 min rest", "5-5-5 min warm-up protocol",
    # one unit of several: count x time, or time per item
    "10-12 stretches x 30 sec", "8-10 stretches x 30 sec", "5 exercises x 30 sec", "8 stations x 45 sec",
    "6-8 stations x 2 min", "4-6 tasks x 2 min each", "5 min each", "2-3 minutes each", "30-60 seconds each",
    "30 sec per condition", "3-5 min per lung segment", "1-2 minutes each direction", "2 min holds",
    "60 sec bouts", "10 min bouts", "5 min intervals", "10 min blocks",
    # mixed units and open spans
    "30 min to 3 hours",
    # a quantity with a free-text qualifier the code cannot type
    "20-30 min moderate", "15-30 min at 50-70% HR", "45 min session (500+ reps)", "30 min structured session",
    "10-20 min total", "simulated work tasks 30-45 min", "age-appropriate 30-60 min", "5-15 min as tolerated",
)


class WholeQuantityIsRead(unittest.TestCase):
    def test_exact_simple_numeric_units(self):
        for text, minutes, seconds in (
            ("30 minutes", [30, 30], ["1800", "1800"]),
            ("20-30 minutes", [20, 30], ["1200", "1800"]),
            ("15-20 min", [15, 20], ["900", "1200"]),
            ("5-10 min", [5, 10], ["300", "600"]),
            ("60 seconds", [1.0, 1.0], ["60", "60"]),
            ("30-60 seconds", [0.5, 1.0], ["30", "60"]),
            ("30-90 seconds", [0.5, 1.5], ["30", "90"]),
            ("45 sec", [0.75, 0.75], ["45", "45"]),
            ("30 s", [0.5, 0.5], ["30", "30"]),
            ("1 minute", [1, 1], ["60", "60"]),
            ("1 hour", [60, 60], ["3600", "3600"]),
            ("20 – 30 min", [20, 30], ["1200", "1800"]),
            ("  20-30 MIN  ", [20, 30], ["1200", "1800"]),
        ):
            with self.subTest(text=text):
                d = dose({"reps": text, "sets": 1, "frequency": "daily"})
                self.assertEqual(d["duration_min"], minutes)
                self.assertEqual(d["duration_seconds"], seconds)
                self.assertEqual(d["duration_source"], "dosage_ranges.reps")
                self.assertEqual(d["duration_withheld"], [])
                self.assertEqual((d["type"], d["reps"], d["quality"]), ("time", None, "ok"))

    def test_supported_explicit_session_quantity(self):
        for text, minutes in (("20-30 min session", [20, 30]), ("30 min session", [30, 30]),
                              ("45-60 min session", [45, 60]), ("60-90 min session", [60, 90])):
            with self.subTest(text=text):
                d = dose({"reps": text, "sets": 1, "frequency": "3x/week"})
                self.assertEqual(d["duration_min"], minutes)
                self.assertEqual(d["type"], "time")

    def test_seconds_are_exact_and_never_rounded_to_hundredths_of_a_minute(self):
        # 20 seconds was stored as 0.33 minutes (19.8 seconds) by round(x / 60, 2).
        d = dose({"reps": "20 seconds"})
        self.assertEqual(d["duration_seconds"], ["20", "20"])
        self.assertEqual(d["duration_min"], [20 / 60, 20 / 60])
        self.assertEqual(dose({"reps": "0.5 min"})["duration_seconds"], ["30", "30"])
        self.assertEqual(dose({"reps": "7.5 seconds"})["duration_seconds"], ["7.5", "7.5"])

    def test_decimal_comma_is_one_number_not_a_five_minute_tail(self):
        # The search read '1,5 min' as 5 minutes.
        d = dose({"reps": "1,5 min"})
        self.assertEqual(d["duration_seconds"], ["90", "90"])
        self.assertEqual(d["duration_min"], [1.5, 1.5])

    def test_numeric_minute_keys_keep_their_reading(self):
        self.assertEqual(dose({"duration_min": 20, "duration_max": 30})["duration_min"], [20, 30])
        self.assertEqual(dose({"duration_min": 20, "duration_max": 30})["duration_seconds"], ["1200", "1800"])
        self.assertEqual(dose({"duration_min": 20, "duration_max": 30})["duration_source"],
                         "dosage_ranges.duration_min/duration_max")
        self.assertEqual(dose({"duration_minutes": 15})["duration_min"], [15, 15])
        self.assertEqual(dose({"duration_minutes": 15})["duration_source"], "dosage_ranges.duration_minutes")

    def test_seconds_key_states_seconds(self):
        # KNEE_ITB_FOAM_ROLL_001 as mounted: the unit is in the key and was not read at all.
        d = dose({"duration_seconds": 60, "frequency": "daily", "sets": 2})
        self.assertEqual(d["duration_seconds"], ["60", "60"])
        self.assertEqual(d["duration_min"], [1.0, 1.0])
        self.assertEqual(d["duration_source"], "dosage_ranges.duration_seconds")
        self.assertEqual(d["type"], "time")

    def test_default_reps_with_an_explicit_unit_is_still_read(self):
        d = dose({}, default_reps="30-60 seconds")
        self.assertEqual(d["duration_min"], [0.5, 1.0])
        self.assertEqual(d["duration_source"], "default_reps")

    def test_time_from_text_is_a_whole_field_reading(self):
        self.assertEqual(time_from_text("20-30 min session"), [20, 30])
        self.assertEqual(time_from_text("30-60 seconds"), [0.5, 1.0])
        self.assertIsNone(time_from_text("observe 3 min then practice 2 min"))
        self.assertIsNone(time_from_text(30))
        self.assertIsNone(time_from_text(None))
        self.assertIsNone(duration_from_text("10"))
        self.assertIsNone(duration_from_text(True))


class PartialStatementIsWithheld(unittest.TestCase):
    def test_live_probe_row_action_obs_001(self):
        # The mounted row, exactly as recorded in live-compound-duration-before.txt.
        source = {"frequency": "daily", "hold_seconds": 0, "reps": "observe 3 min then practice 2 min", "sets": 1}
        row = normalize_rows([{"exercise_id": "ACTION_OBS_001", "specialty": "neuro", "dosage_ranges": dict(source),
                               "default_sets": "1", "default_reps": "observe 3 min then practice 2 min",
                               "default_hold": "0", "default_frequency": "daily"}])[0]
        d = row["dose_v1"]
        self.assertIsNone(d["duration_min"])
        self.assertIsNone(d["duration_seconds"])
        self.assertIsNone(d["reps"])
        self.assertEqual(d["type"], "unknown")
        self.assertEqual(d["sets"], [1, 1])
        self.assertEqual(row["dosage_ranges"], source)  # the stored value is untouched
        self.assertIn(("dosage_ranges.reps", "observe 3 min then practice 2 min"), withheld_texts(d))
        bounds = engine.dose_bounds(row)
        self.assertNotIn("duration_min", bounds)  # the live probe's assertion
        self.assertEqual(bounds.get("sets"), [1, 1])
        self.assertEqual(bounds["schedule"]["raw"], "daily")

    def test_every_stored_partial_statement_withholds_the_number_and_keeps_the_text(self):
        for text in PARTIAL_STATEMENTS:
            with self.subTest(text=text):
                self.assertIsNone(time_from_text(text))
                d = dose({"reps": text, "sets": 1, "frequency": "daily"}, default_reps=text)
                self.assertIsNone(d["duration_min"])
                self.assertIsNone(d["duration_seconds"])
                self.assertIsNone(d["duration_source"])
                self.assertIsNone(d["reps"])
                self.assertNotEqual(d["type"], "time")
                self.assertEqual(withheld_texts(d), [("dosage_ranges.reps", text), ("default_reps", text)])
                self.assertTrue(all(w["reason"] == "not_a_whole_quantity" for w in d["duration_withheld"]))

    def test_multiple_components_are_not_summed_or_reduced_to_the_first(self):
        d = dose({"reps": "30 min aerobic + 20 min strength", "sets": 1, "frequency": "3x/week"})
        self.assertNotIn(d["duration_min"], ([30, 30], [20, 20], [50, 50], [20, 30]))
        self.assertIsNone(d["duration_min"])

    def test_weekly_target_is_not_a_session_duration(self):
        for text in ("150 min/week aerobic + 2x strength", "150 min per week moderate", "150 min/week",
                     "150 minutes per week"):
            with self.subTest(text=text):
                self.assertIsNone(dose({"reps": text, "frequency": "3-5x per week"})["duration_min"])

    def test_rest_interval_is_not_a_session_duration(self):
        for text in ("break every 30 min sitting", "4 min work / 3 min rest", "30 sec work / 60 sec rest",
                     "rest 2 min"):
            with self.subTest(text=text):
                self.assertIsNone(dose({"reps": text, "frequency": "all day"})["duration_min"])

    def test_repetition_time_products_are_not_multiplied_or_reduced(self):
        for text in ("10-12 stretches x 30 sec", "10-12 stretches x30sec", "8 stations x 45 sec", "3x30 sec",
                     "3 x 30 sec", "5 exercises x 30 sec", "6-8 stations x 2 min"):
            with self.subTest(text=text):
                d = dose({"reps": text, "sets": 1, "frequency": "daily"})
                self.assertIsNone(d["duration_min"])
                self.assertIsNone(d["reps"])      # '10-12' is not silently taken as the repetition count either
                self.assertIsNone(d["hold_s"])    # and 30 sec is not silently taken as a hold
                self.assertEqual(d["type"], "unknown")
                self.assertEqual(d["quality"], "incomplete")

    def test_negative_fraction_and_mixed_unit_spellings_state_no_number(self):
        # The search read '-5 min' as 5, '1/2 min' as 2, '1 min 30 sec' as 1 and '1 h 30 min' as 30 minutes.
        for text in ("-5 min", "- 5 min", "1/2 min", "1 1/2 min", "1 min 30 sec", "1 h 30 min", "2 min 30",
                     "30 min to 3 hours", "5+ min", ">5 min", "~5 min", "up to 30 min", "5 min+", "30-20 min",
                     "0 min", "0-0 seconds", "5..6 min", "5 - - 6 min", "1e3 min", "5 minute walk"):
            with self.subTest(text=text):
                self.assertIsNone(time_from_text(text))
                d = dose({"reps": text})
                self.assertIsNone(d["duration_min"])
                self.assertIsNone(d["duration_seconds"])

    def test_non_time_units_are_not_time(self):
        for text in ("30m each side", "40m walks", "4 x 30m sprints", "10 meters", "5 m", "3 sets", "10 reps",
                     "50-100 repetitions total", "continuous wear 3-5 days", "12 weeks", "5 months"):
            with self.subTest(text=text):
                d = dose({"reps": text})
                self.assertIsNone(d["duration_min"])

    def test_default_reps_alone_is_withheld_the_same_way(self):
        # Scope B rows before alignment: the text exists only in the default column.
        d = dose({}, default_reps="break every 30 min sitting")
        self.assertIsNone(d["duration_min"])
        self.assertEqual(withheld_texts(d), [("default_reps", "break every 30 min sitting")])
        self.assertNotIn("duration_min", explicit_default_bounds({"default_reps": "break every 30 min sitting"}))
        self.assertNotIn("duration_min", explicit_default_bounds({"default_reps": "10-12 stretches x 30 sec"}))


class RepetitionsStayRepetitions(unittest.TestCase):
    def test_bare_numbers_are_never_time(self):
        for value, reps in ((10, [10, 10]), ("10", [10, 10]), ("10-12", [10, 12]), ("8 – 12", [8, 12])):
            with self.subTest(value=value):
                d = dose({"reps": value, "sets": 3, "frequency": "daily"})
                self.assertEqual(d["reps"], reps)
                self.assertIsNone(d["duration_min"])
                self.assertIsNone(d["duration_seconds"])
                self.assertEqual(d["duration_withheld"], [])
                self.assertEqual(d["type"], "reps")
        d = dose({"reps_min": 8, "reps_max": 12}, default_reps="10")
        self.assertEqual((d["reps"], d["duration_min"], d["type"]), ([8, 12], None, "reps"))

    def test_explicit_rep_keys_survive_an_ambiguous_time_statement(self):
        # Clearing the ambiguous duration must not move numbers between dimensions.
        d = dose({"reps_min": 10, "reps_max": 12, "reps": "10-12 stretches x 30 sec", "sets": 1})
        self.assertEqual(d["reps"], [10, 12])
        self.assertIsNone(d["duration_min"])
        self.assertEqual(d["type"], "reps")
        self.assertEqual(withheld_texts(d), [("dosage_ranges.reps", "10-12 stretches x 30 sec")])

    def test_whole_time_statement_in_the_reps_field_is_time_not_repetitions(self):
        d = dose({"reps_min": 1, "reps_max": 1, "reps": "30-60 seconds"})
        self.assertEqual((d["reps"], d["duration_min"], d["type"]), (None, [0.5, 1.0], "time"))

    def test_hold_text_in_minutes_is_not_read_as_seconds(self):
        # ACL_KNEE_EXT_STRETCH_001 as mounted.
        d = dose({"hold_seconds": "10-15 minutes", "sets": 1})
        self.assertIsNone(d["hold_s"])
        self.assertIsNone(d["duration_min"])

    def test_num_range_reads_only_non_negative_finite_numbers(self):
        self.assertEqual(num_range({"reps_min": 8, "reps_max": 12}, "reps_min", "reps_max", "reps"), [8, 12])
        self.assertEqual(num_range({"sets": "2-3"}, "sets_min", "sets_max", "sets"), [2, 3])
        self.assertIsNone(num_range({"sets": "2-3 sets"}, "sets_min", "sets_max", "sets"))
        self.assertIsNone(num_range({"reps": "-5"}, "reps_min", "reps_max", "reps"))
        for bad in (True, False, -5, float("nan"), float("inf")):
            with self.subTest(bad=bad):
                self.assertIsNone(num_range({"reps_min": bad}, "reps_min", "reps_max"))
                self.assertIsNone(num_range({"reps": bad}, "reps_min", "reps_max", "reps"))
                self.assertIsNone(dose({"duration_min": bad})["duration_min"])
                self.assertIsNone(dose({"duration_minutes": bad})["duration_min"])
                self.assertIsNone(dose({"duration_seconds": bad})["duration_min"])
        self.assertIsNone(dose({"duration_min": 0, "duration_max": 0})["duration_min"])
        self.assertIsNone(dose({"duration_min": -10, "duration_max": 20})["duration_min"])


class ConflictingStatementsAreWithheld(unittest.TestCase):
    def test_agreeing_statements_are_one_duration(self):
        # CR_WARMUP_SEATED_MARCH_001 as mounted: 1 minute and 60 seconds.
        d = dose({"duration_min": 1, "duration_seconds": 60, "frequency": "every_session", "reps_max": 1,
                  "reps_min": 1})
        self.assertEqual(d["duration_min"], [1, 1])
        self.assertEqual(d["duration_seconds"], ["60", "60"])
        self.assertEqual(d["duration_withheld"], [])

    def test_disagreeing_statements_give_no_number(self):
        # CR_WARMUP_ARM_SWINGS_001 as mounted: duration_min 1 was offered although the row also says 30 seconds.
        d = dose({"duration_min": 1, "duration_seconds": 30, "frequency": "every_session", "reps_max": 1,
                  "reps_min": 1})
        self.assertIsNone(d["duration_min"])
        self.assertIsNone(d["duration_seconds"])
        self.assertEqual({w["reason"] for w in d["duration_withheld"]}, {"conflicting_statements"})
        self.assertEqual({w["field"] for w in d["duration_withheld"]},
                         {"dosage_ranges.duration_min/duration_max", "dosage_ranges.duration_seconds"})
        self.assertEqual(d["reps"], [1, 1])  # the explicit repetition keys are untouched

    def test_numeric_key_and_disagreeing_text(self):
        d = dose({"duration_minutes": 20, "reps": "30 min session"})
        self.assertIsNone(d["duration_min"])
        self.assertEqual({w["reason"] for w in d["duration_withheld"]}, {"conflicting_statements"})
        agree = dose({"duration_minutes": 30, "reps": "30 min session"})
        self.assertEqual(agree["duration_min"], [30, 30])


class DefaultColumnsUseTheSameReading(unittest.TestCase):
    def test_explicit_default_bounds_values(self):
        self.assertEqual(explicit_default_bounds({"default_reps": "20-30 min session"})["duration_min"], [20, 30])
        self.assertEqual(explicit_default_bounds({"default_reps": "30-60 seconds"})["duration_min"], [0.5, 1.0])
        self.assertEqual(explicit_default_bounds({"default_reps": "10"}), {"reps": [10, 10]})
        self.assertEqual(explicit_default_bounds({"default_reps": "10 reps"}), {"reps": [10, 10]})
        self.assertEqual(explicit_default_bounds({"default_hold": "10-15 minutes"}), {"hold_s": [600, 900]})
        self.assertEqual(explicit_default_bounds({"default_hold": "30"}), {"hold_s": [30, 30]})
        self.assertEqual(explicit_default_bounds({"default_reps": "0 min"}), {})


if __name__ == "__main__":
    unittest.main()
