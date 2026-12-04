"""Duration authority: the root gaps left open by the two final reviews (2026-11-29, findings E2-E6).

A number is offered only when every duration statement on the row was read and they agree. A statement that was
not read, an invalid interval, a one-sided bound and a disagreement all give no number, and every such statement
stays verbatim in `duration_withheld`. Rows marked "as stored" are registry values; the rest are the reviewers'
reproductions or spelling variants of them. Nothing here is a recommended dose.
"""
import json
import math
import unittest

from uzcure_v4.dose import normalize_rows
from uzcure_v4.exact_duration import canonical_seconds


def dose(ranges=None, **columns):
    row = {"exercise_id": "DURATION_GAP_CASE", "specialty": "test", "dosage_ranges": ranges or {}, **columns}
    return normalize_rows([row])[0]["dose_v1"]


def withheld(d):
    return {(w["field"], w["text"], w["reason"]) for w in d["duration_withheld"]}


def stated(**keys):
    return json.dumps(keys, ensure_ascii=False, sort_keys=True)


class NoNumber(unittest.TestCase):
    def assertNoDuration(self, d):
        self.assertIsNone(d["duration_min"])
        self.assertIsNone(d["duration_seconds"])
        self.assertIsNone(d["duration_source"])
        self.assertNotEqual(d["type"], "time")


class E2UnreadStatementBlocksTheNumber(NoNumber):
    def test_numeric_key_beside_a_compound_statement(self):
        d = dose({"duration_minutes": 20, "reps": "observe 3 min then practice 2 min", "sets": 1})
        self.assertNoDuration(d)
        self.assertEqual(withheld(d), {
            ("dosage_ranges.reps", "observe 3 min then practice 2 min", "not_a_whole_quantity"),
            ("dosage_ranges.duration_minutes", stated(duration_minutes=20), "other_statement_not_read")})

    def test_production_row_as_stored_als_aerobic_submax_001(self):
        # 42 production rows have this shape: a 10-30 minute range beside a default the parser cannot read.
        d = dose({"sets_min": 1, "sets_max": 2, "reps_min": 1, "reps_max": 1, "hold_max": 0, "rpe_max": 14,
                  "duration_min": 10, "duration_max": 30},
                 default_sets="1", default_reps="15-30 min at 50-70% HR", default_hold="0")
        self.assertNoDuration(d)
        self.assertEqual(withheld(d), {
            ("default_reps", "15-30 min at 50-70% HR", "not_a_whole_quantity"),
            ("dosage_ranges.duration_min/duration_max", stated(duration_min=10, duration_max=30),
             "other_statement_not_read")})
        self.assertEqual((d["sets"], d["reps"]), ([1, 2], [1, 1]))  # explicit count keys are not touched

    def test_invalid_key_beside_a_valid_key(self):
        d = dose({"duration_min": -5, "duration_minutes": 20})
        self.assertNoDuration(d)
        self.assertEqual(withheld(d), {
            ("dosage_ranges.duration_min/duration_max", stated(duration_min=-5), "not_a_positive_interval"),
            ("dosage_ranges.duration_minutes", stated(duration_minutes=20), "other_statement_not_read")})

    def test_reversed_range_beside_a_valid_key(self):
        d = dose({"duration_min": 30, "duration_max": 20, "duration_minutes": 15})
        self.assertNoDuration(d)
        self.assertIn(("dosage_ranges.duration_min/duration_max", stated(duration_min=30, duration_max=20),
                       "not_a_positive_interval"), withheld(d))
        self.assertIn(("dosage_ranges.duration_minutes", stated(duration_minutes=15), "other_statement_not_read"),
                      withheld(d))

    def test_agreeing_statements_with_nothing_unread_still_give_the_number(self):
        d = dose({"duration_minutes": 30, "reps": "30 min session"}, default_reps="30 minutes")
        self.assertEqual((d["duration_min"], d["duration_seconds"]), ([30, 30], ["1800", "1800"]))
        self.assertEqual(d["duration_withheld"], [])


class E3OnlyPositiveIntervals(NoNumber):
    def test_zero_lower_bound_is_not_a_duration(self):
        for ranges in ({"duration_min": 0, "duration_max": 30}, {"duration_minutes": 0}, {"duration_seconds": 0},
                       {"duration_seconds_min": 0, "duration_seconds_max": 45},
                       {"duration_minutes_min": 0, "duration_minutes_max": 5}, {"duration_seconds": "0-30"}):
            with self.subTest(ranges=ranges):
                d = dose(ranges)
                self.assertNoDuration(d)
                self.assertEqual([w["reason"] for w in d["duration_withheld"]], ["not_a_positive_interval"])
                self.assertEqual(json.loads(d["duration_withheld"][0]["text"]), ranges)

    def test_every_emitted_bound_is_a_canonical_positive_wire_value(self):
        for ranges in ({"duration_min": 0.5, "duration_max": 30}, {"duration_seconds": 7.5}, {"reps": "1,5 min"},
                       {"duration_seconds_min": 0.1, "duration_seconds_max": 0.3}, {"duration_minutes": 0.1},
                       {"duration_seconds": "20"}, {"duration": "45 sec"}):
            with self.subTest(ranges=ranges):
                seconds = dose(ranges)["duration_seconds"]
                self.assertIsNotNone(seconds)
                self.assertEqual([canonical_seconds(s) for s in seconds], seconds)

    def test_a_value_beyond_the_wire_contract_is_withheld(self):
        d = dose({"duration_seconds": 10 ** 70})
        self.assertNoDuration(d)
        self.assertEqual([w["reason"] for w in d["duration_withheld"]], ["exceeds_exact_contract"])


class E4TimeInTheRepsFieldIsNeverRepetitions(NoNumber):
    def test_time_encoded_reps_do_not_survive_a_duration_conflict(self):
        d = dose({"reps_min": 1, "reps_max": 1, "reps": "30-60 seconds", "duration_minutes": 10})
        self.assertNoDuration(d)
        self.assertIsNone(d["reps"])
        self.assertEqual(d["type"], "unknown")
        self.assertEqual(withheld(d), {
            ("dosage_ranges.reps", "30-60 seconds", "conflicting_statements"),
            ("dosage_ranges.duration_minutes", stated(duration_minutes=10), "conflicting_statements")})

    def test_time_encoded_reps_do_not_survive_an_unread_statement_or_an_invalid_quantity(self):
        for ranges, columns in (({"reps_min": 1, "reps_max": 1, "reps": "30-60 seconds"},
                                 {"default_reps": "30-60 seconds each"}),
                                ({"reps_min": 1, "reps_max": 1, "reps": "0 min"}, {}),
                                ({"reps_min": 1, "reps_max": 1, "reps": "60-30 seconds"}, {})):
            with self.subTest(ranges=ranges):
                d = dose(ranges, **columns)
                self.assertNoDuration(d)
                self.assertIsNone(d["reps"])
                self.assertIn(ranges["reps"], [w["text"] for w in d["duration_withheld"]])

    def test_repetition_keys_beside_other_text_are_kept(self):
        # Not a time quantity as a whole: the count keys are their own statement (parser test, same rule).
        d = dose({"reps_min": 10, "reps_max": 12, "reps": "10-12 stretches x 30 sec", "sets": 1})
        self.assertEqual((d["reps"], d["type"]), ([10, 12], "reps"))
        # CR_WARMUP_ARM_SWINGS_001 as stored: no reps text at all, so the count keys stay; the duration does not.
        d = dose({"duration_min": 1, "duration_seconds": 30, "frequency": "every_session", "hr_response": "minimal",
                  "reps_max": 1, "reps_min": 1})
        self.assertNoDuration(d)
        self.assertEqual(d["reps"], [1, 1])


class E5EveryDurationKeyIsReadOrWithheld(NoNumber):
    def test_range_keys_that_name_their_unit(self):
        d = dose({"duration_seconds_min": 30, "duration_seconds_max": 60, "sets": 2})
        self.assertEqual((d["duration_seconds"], d["duration_min"], d["type"]), (["30", "60"], [0.5, 1.0], "time"))
        self.assertEqual(d["duration_source"], "dosage_ranges.duration_seconds_min/duration_seconds_max")
        d = dose({"duration_minutes_min": 20, "duration_minutes_max": 30})
        self.assertEqual((d["duration_seconds"], d["duration_min"]), (["1200", "1800"], [20, 30]))
        self.assertEqual(d["duration_source"], "dosage_ranges.duration_minutes_min/duration_minutes_max")
        self.assertEqual(dose({"duration_seconds_min": "30", "duration_seconds_max": "60"})["duration_seconds"],
                         ["30", "60"])

    def test_one_sided_bound_gives_no_number_and_no_invented_other_side(self):
        for ranges in ({"duration_max": 30}, {"duration_seconds_min": 30}, {"duration_seconds_max": 60},
                       {"duration_minutes_min": 20}, {"duration_minutes_max": 30}):
            with self.subTest(ranges=ranges):
                d = dose({**ranges, "sets": 1})
                self.assertNoDuration(d)
                self.assertEqual([w["reason"] for w in d["duration_withheld"]], ["one_sided_bound"])
                self.assertEqual(json.loads(d["duration_withheld"][0]["text"]), ranges)

    def test_duration_min_alone_is_not_an_exact_duration(self):
        # The platform reads it as an open minimum, this file read it as exactly that many minutes.
        d = dose({"duration_min": 20, "sets": 1})
        self.assertNoDuration(d)
        self.assertEqual(withheld(d), {("dosage_ranges.duration_min/duration_max", stated(duration_min=20),
                                        "minimum_or_exact_not_stated")})

    def test_duration_min_alone_is_confirmed_only_by_an_equal_statement(self):
        # 162 mounted rows as stored: duration_min and duration_minutes with the same value.
        d = dose({"duration_min": 20, "duration_minutes": 20})
        self.assertEqual((d["duration_min"], d["duration_seconds"], d["duration_withheld"]),
                         ([20, 20], ["1200", "1200"], []))
        # CR_WARMUP_SEATED_MARCH_001 as stored.
        d = dose({"duration_min": 1, "duration_seconds": 60, "frequency": "every_session", "reps_max": 1,
                  "reps_min": 1, "tempo": "slow_to_moderate", "hr_response": "minimal"})
        self.assertEqual((d["duration_min"], d["duration_seconds"], d["duration_withheld"]),
                         ([1, 1], ["60", "60"], []))
        # A longer exact statement fits an open minimum but not the exact reading: the two readings differ.
        d = dose({"duration_min": 20, "duration_minutes": 30})
        self.assertNoDuration(d)
        self.assertEqual({w["reason"] for w in d["duration_withheld"]}, {"conflicting_statements"})

    def test_one_sided_bound_must_contain_the_stated_duration(self):
        d = dose({"duration_max": 30, "duration_minutes": 20})
        self.assertEqual((d["duration_min"], d["duration_withheld"]), ([20, 20], []))
        self.assertEqual(d["duration_source"], "dosage_ranges.duration_minutes")
        d = dose({"duration_max": 30, "duration_minutes": 45})
        self.assertNoDuration(d)
        self.assertEqual({w["reason"] for w in d["duration_withheld"]}, {"conflicting_statements"})
        d = dose({"duration_seconds_min": 90, "duration_seconds": 60})
        self.assertNoDuration(d)
        # Two one-sided bounds on different keys are not joined into an interval.
        d = dose({"duration_seconds_min": 30, "duration_minutes_max": 2})
        self.assertNoDuration(d)
        self.assertEqual({w["reason"] for w in d["duration_withheld"]}, {"one_sided_bound"})

    def test_text_under_a_unit_key_is_read_with_that_unit(self):
        for ranges, seconds in (({"duration_seconds": "30-60"}, ["30", "60"]),
                                ({"duration_seconds": "30-60 seconds"}, ["30", "60"]),
                                ({"duration_seconds": "20"}, ["20", "20"]),
                                ({"duration_minutes": "20-30 min"}, ["1200", "1800"]),
                                ({"duration_minutes": "1,5"}, ["90", "90"]),
                                ({"duration": "45 sec"}, ["45", "45"]),
                                ({"duration": "20-30 min session"}, ["1200", "1800"])):
            with self.subTest(ranges=ranges):
                d = dose(ranges)
                self.assertEqual(d["duration_seconds"], seconds)
                self.assertEqual(d["duration_source"], "dosage_ranges." + next(iter(ranges)))
                self.assertEqual(d["duration_withheld"], [])

    def test_text_that_is_not_one_quantity_in_the_key_unit_is_withheld_verbatim(self):
        for ranges, reason in (({"duration_minutes": "30 sec"}, "unit_conflicts_with_key"),
                               ({"duration_seconds": "2 min"}, "unit_conflicts_with_key"),
                               ({"duration_seconds": "about 30"}, "not_a_whole_quantity"),
                               ({"duration_minutes": "20 then 10"}, "not_a_whole_quantity"),
                               ({"duration": "3 min work / 2 min rest"}, "not_a_whole_quantity"),
                               ({"duration_seconds": "60-30"}, "not_a_positive_interval"),
                               ({"duration_minutes": [20, 30]}, "not_a_whole_quantity"),
                               ({"duration_seconds": {"low": 30}}, "not_a_whole_quantity")):
            with self.subTest(ranges=ranges):
                d = dose(ranges)
                self.assertNoDuration(d)
                self.assertEqual([w["reason"] for w in d["duration_withheld"]], [reason])
                self.assertEqual(json.loads(d["duration_withheld"][0]["text"]), ranges)

    def test_bare_duration_key_states_no_unit(self):
        # The platform reads a bare number here as minutes. No stored row has the key; no unit is assumed.
        for value in (30, 0.5, "30", "20-30"):
            with self.subTest(value=value):
                d = dose({"duration": value, "sets": 1})
                self.assertNoDuration(d)
                self.assertEqual(withheld(d), {("dosage_ranges.duration", stated(duration=value),
                                                "unit_not_stated")})

    def test_no_recognised_key_is_dropped_silently(self):
        keys = ("duration", "duration_min", "duration_max", "duration_minutes", "duration_seconds",
                "duration_seconds_min", "duration_seconds_max", "duration_minutes_min", "duration_minutes_max")
        for key in keys:
            for value in (True, False, -5, 0, float("nan"), float("inf"), "x", "5 minute walk", [1], {"a": 1}, 12,
                          "", "   "):
                with self.subTest(key=key, value=value):
                    d = dose({key: value})
                    if d["duration_seconds"] is None:
                        self.assertEqual(len(d["duration_withheld"]), 1)
                        self.assertIn(json.dumps(key), d["duration_withheld"][0]["text"])
                    else:
                        self.assertEqual(d["duration_withheld"], [])
            with self.subTest(key=key, value=None):
                d = dose({key: None})  # JSON null states nothing
                self.assertIsNone(d["duration_seconds"])
                self.assertEqual(d["duration_withheld"], [])

    def test_a_blank_value_is_malformed_not_absent(self):
        # The platform gives no bound when a range key holds an empty string; a valid neighbour is not promoted.
        for ranges in ({"duration_min": 20, "duration_max": 30, "duration_seconds_min": ""},
                       {"duration_minutes": 20, "duration_seconds": "  "}, {"duration_min": "", "duration_max": 30}):
            with self.subTest(ranges=ranges):
                d = dose(ranges)
                self.assertNoDuration(d)
                self.assertEqual({k for w in d["duration_withheld"] for k in json.loads(w["text"])}, set(ranges))


class E6IntensityIsAStoredPositiveNumber(unittest.TestCase):
    def test_flags_and_non_finite_values_are_not_an_intensity(self):
        for bad in (True, False, float("nan"), float("inf"), float("-inf"), -5, 0, "14", [14], None):
            with self.subTest(bad=bad):
                self.assertIsNone(dose({"rpe_max": bad, "sets": 2, "reps": 10})["intensity"])

    def test_stored_values_keep_their_reading(self):
        # Every rpe_max in the three corpora is one of these integers.
        for value, scale in ((6, "RPE0-10"), (8, "RPE0-10"), (10, "RPE0-10"), (13, "Borg6-20"), (14, "Borg6-20"),
                             (15, "Borg6-20"), (16, "Borg6-20")):
            with self.subTest(value=value):
                self.assertEqual(dose({"rpe_max": value})["intensity"], {"scale": scale, "max": value})
        self.assertTrue(math.isfinite(dose({"rpe_max": 7.5})["intensity"]["max"]))


if __name__ == "__main__":
    unittest.main()
