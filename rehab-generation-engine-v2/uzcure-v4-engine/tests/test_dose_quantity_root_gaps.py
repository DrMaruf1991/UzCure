"""Sets, repetitions and hold: the same root as the duration gaps (2026-11-29), in the generic quantity reader.

`num_range` read the first bound it found as the whole quantity. `hold_max` alone became an exact hold (72 mounted
and 532 production rows as stored), `reps_min` alone an exact count, a reversed pair was silently swapped, a
malformed second bound was skipped and a disagreeing flat value was ignored. The platform (`_bounds` in
registry_dose_support) reads a single bound as one side with the other open.

Now a `[low, high]` is offered only from a statement that is itself closed: an explicit pair or a whole flat
number or range. A single bound is kept as that one side in `quantity_limits`. A malformed, reversed or
disagreeing statement gives no number and stays verbatim in `quantity_withheld`. No side is made up and nothing
is swapped, intersected or defaulted. Rows marked "as stored" are registry values; none is a recommended dose.
"""
import json
import unittest

from uzcure_v4.dose import explicit_default_bounds, normalize_rows, num_range, parse_frequency

DIMENSIONS = ("sets", "reps", "hold_s")


def dose(ranges=None, **columns):
    row = {"exercise_id": "QUANTITY_GAP_CASE", "specialty": "test", "dosage_ranges": ranges or {}, **columns}
    return normalize_rows([row])[0]["dose_v1"]


def withheld(d, dimension=None):
    return {(w["dimension"], w["field"], w["text"], w["reason"]) for w in d["quantity_withheld"]
            if dimension in (None, w["dimension"])}


def stated(**keys):
    return json.dumps(keys, ensure_ascii=False, sort_keys=True)


def limit(low, high, source):
    return {"min": low, "max": high, "source": source}


class StoredShapesKeepTheirReading(unittest.TestCase):
    def test_closed_pairs_and_whole_flat_values(self):
        for ranges, expected in (
            ({"sets_min": 1, "sets_max": 3}, {"sets": [1, 3]}),
            ({"reps_min": 5, "reps_max": 15}, {"reps": [5, 15]}),
            ({"reps_min": 1, "reps_max": 1}, {"reps": [1, 1]}),
            ({"sets": 3, "reps": 10, "hold_seconds": 5}, {"sets": [3, 3], "reps": [10, 10], "hold_s": [5, 5]}),
            ({"sets": "2-3", "reps": "10-15"}, {"sets": [2, 3], "reps": [10, 15]}),
            ({"reps": "8 – 12"}, {"reps": [8, 12]}),
            ({"hold_seconds": 30}, {"hold_s": [30, 30]}),
            ({"hold_seconds": "30"}, {"hold_s": [30, 30]}),
            ({"sets": 2.5}, {"sets": [2.5, 2.5]}),
        ):
            with self.subTest(ranges=ranges):
                d = dose(ranges)
                for name in DIMENSIONS:
                    self.assertEqual(d[name], expected.get(name), name)
                self.assertEqual(d["quantity_limits"], {})
                self.assertEqual(d["quantity_withheld"], [])

    def test_zero_hold_is_the_stored_no_hold_sentinel(self):
        # 910 mounted rows state hold_max 0 and 496 state hold_seconds 0: no hold, and nothing to report.
        for ranges in ({"hold_max": 0}, {"hold_seconds": 0}, {"hold_seconds": "0"}, {"hold_min": 0, "hold_max": 0},
                       {"hold_max": 0, "hold_seconds": 0}):
            with self.subTest(ranges=ranges):
                d = dose({**ranges, "sets": 3, "reps": 10})
                self.assertIsNone(d["hold_s"])
                self.assertEqual(d["quantity_limits"], {})
                self.assertEqual(d["quantity_withheld"], [])
                self.assertEqual((d["sets"], d["reps"], d["type"]), ([3, 3], [10, 10], "reps"))

    def test_text_that_is_not_a_quantity_states_no_number_and_is_kept(self):
        # Stored values: sets 'multiple' (12 rows), '1-3 treatments', reps 'as tolerated', '10 each direction'.
        for key, name, text in (("sets", "sets", "multiple"), ("sets", "sets", "1-3 treatments"),
                                ("sets", "sets", "16 sessions"), ("reps", "reps", "as tolerated"),
                                ("reps", "reps", "10 each direction"), ("reps", "reps", "6-15 RM progressive"),
                                ("hold_seconds", "hold_s", "until fatigue")):
            with self.subTest(text=text):
                d = dose({key: text})
                self.assertIsNone(d[name])
                self.assertEqual(withheld(d), {(name, "dosage_ranges." + key, stated(**{key: text}),
                                                "not_a_whole_quantity")})

    def test_time_text_in_reps_belongs_to_the_duration_reader(self):
        for text in ("30-60 seconds", "20-30 min session", "observe 3 min then practice 2 min", "5 min each"):
            with self.subTest(text=text):
                d = dose({"reps": text, "sets": 1})
                self.assertIsNone(d["reps"])
                self.assertEqual(withheld(d, "reps"), set())  # read or kept once, in the duration fields


class OneSidedBoundIsOneSide(unittest.TestCase):
    def test_receipted_bulk_shape_hold_max_is_an_upper_limit_not_an_exact_hold(self):
        # AMPUPROS_005 as mounted (72 mounted and 532 production rows state a positive hold_max and no hold_min).
        d = dose({"hold_max": 60, "reps_max": 10, "reps_min": 3, "rpe_max": 13, "sets_max": 3, "sets_min": 1})
        self.assertIsNone(d["hold_s"])  # was [60, 60]: the lower side was made up
        self.assertEqual(d["quantity_limits"], {"hold_s": limit(None, 60, "dosage_ranges.hold_min/hold_max")})
        self.assertEqual(d["quantity_withheld"], [])
        self.assertEqual((d["sets"], d["reps"]), ([1, 3], [3, 10]))

    def test_a_single_bound_never_becomes_an_interval(self):
        for ranges, name, expected in (
            ({"reps_min": 8}, "reps", limit(8, None, "dosage_ranges.reps_min/reps_max")),
            ({"reps_max": 12}, "reps", limit(None, 12, "dosage_ranges.reps_min/reps_max")),
            ({"sets_min": 2}, "sets", limit(2, None, "dosage_ranges.sets_min/sets_max")),
            ({"sets_max": 3}, "sets", limit(None, 3, "dosage_ranges.sets_min/sets_max")),
            ({"hold_min": 5}, "hold_s", limit(5, None, "dosage_ranges.hold_min/hold_max")),
            ({"hold_max": 30}, "hold_s", limit(None, 30, "dosage_ranges.hold_min/hold_max")),
            ({"hold_seconds_max": 45}, "hold_s", limit(None, 45, "dosage_ranges.hold_seconds_min/hold_seconds_max")),
            ({"hold_minutes_min": 2}, "hold_s", limit(120, None, "dosage_ranges.hold_minutes_min/hold_minutes_max")),
            ({"reps_min": "8"}, "reps", limit(8, None, "dosage_ranges.reps_min/reps_max")),
        ):
            with self.subTest(ranges=ranges):
                d = dose(ranges)
                self.assertIsNone(d[name])
                self.assertEqual(d["quantity_limits"], {name: expected})
                self.assertEqual(d["quantity_withheld"], [])

    def test_a_single_bound_alone_is_not_a_repetition_dose(self):
        d = dose({"reps_min": 8, "sets": 3, "frequency": "daily"})
        self.assertEqual((d["reps"], d["type"], d["quality"]), (None, "unknown", "incomplete"))

    def test_hold_min_is_read_and_closes_the_interval_only_with_hold_max(self):
        d = dose({"hold_min": 5, "hold_max": 10})
        self.assertEqual((d["hold_s"], d["quantity_limits"], d["quantity_withheld"]), ([5, 10], {}, []))  # was [10, 10]
        d = dose({"hold_min": 0, "hold_max": 30})
        self.assertEqual(d["hold_s"], [0, 30])

    def test_a_bound_and_a_whole_value_it_contains(self):
        for ranges, name, value in (({"hold_max": 30, "hold_seconds": 20}, "hold_s", [20, 20]),
                                    ({"reps_min": 8, "reps": 10}, "reps", [10, 10]),
                                    ({"sets_max": 3, "sets": "2-3"}, "sets", [2, 3])):
            with self.subTest(ranges=ranges):
                d = dose(ranges)
                self.assertEqual((d[name], d["quantity_limits"], d["quantity_withheld"]), (value, {}, []))

    def test_bounds_on_different_keys_are_not_joined_into_an_interval(self):
        d = dose({"hold_min": 5, "hold_seconds_max": 10})
        self.assertIsNone(d["hold_s"])
        self.assertEqual(d["quantity_limits"], {"hold_s": limit(
            5, 10, "dosage_ranges.hold_min/hold_max, dosage_ranges.hold_seconds_min/hold_seconds_max")})


class MalformedReversedAndConflictingGiveNoNumber(unittest.TestCase):
    def assertWithheld(self, d, name, reasons, keys):
        self.assertIsNone(d[name])
        self.assertNotIn(name, d["quantity_limits"])
        entries = [w for w in d["quantity_withheld"] if w["dimension"] == name]
        self.assertEqual({w["reason"] for w in entries}, set(reasons))
        self.assertEqual({k for w in entries for k in json.loads(w["text"])}, set(keys))

    def test_a_malformed_second_bound_is_not_skipped(self):
        # Each of these gave [first, first] before: the bound that could not be read was dropped.
        for bad in ("x", "", "  ", True, False, -5, float("nan"), float("inf"), [12], {"a": 1}, "12 reps"):
            for ranges, name in (({"reps_min": 8, "reps_max": bad}, "reps"), ({"sets_min": 2, "sets_max": bad}, "sets"),
                                 ({"hold_min": bad, "hold_max": 30}, "hold_s"),
                                 ({"reps_min": bad, "reps_max": 12}, "reps")):
                with self.subTest(ranges=ranges):
                    self.assertWithheld(dose(ranges), name, {"not_a_valid_bound"}, ranges)

    def test_a_malformed_bound_is_not_replaced_by_the_flat_value(self):
        d = dose({"reps_min": "x", "reps": 10})
        self.assertWithheld(d, "reps", {"not_a_valid_bound", "other_statement_not_read"}, {"reps_min", "reps"})
        d = dose({"hold_max": True, "hold_seconds": 20})
        self.assertWithheld(d, "hold_s", {"not_a_valid_bound", "other_statement_not_read"}, {"hold_max", "hold_seconds"})

    def test_a_reversed_pair_is_not_swapped(self):
        for ranges, name in (({"reps_min": 12, "reps_max": 8}, "reps"), ({"sets_min": 3, "sets_max": 1}, "sets"),
                             ({"hold_min": 30, "hold_max": 10}, "hold_s"),
                             ({"hold_seconds_min": 30, "hold_seconds_max": 10}, "hold_s"),
                             ({"reps": "12-8"}, "reps"), ({"sets": "3-1"}, "sets"), ({"hold_seconds": "30-10"}, "hold_s")):
            with self.subTest(ranges=ranges):
                self.assertWithheld(dose(ranges), name, {"reversed_bounds"}, ranges)
        self.assertIsNone(num_range({"reps_min": 12, "reps_max": 8}, "reps_min", "reps_max", "reps"))
        self.assertIsNone(num_range({"reps": "12-8"}, "reps_min", "reps_max", "reps"))

    def test_a_flat_value_that_disagrees_with_the_pair_is_not_ignored(self):
        for ranges, name in (({"sets_min": 1, "sets_max": 3, "sets": 5}, "sets"),
                             ({"reps_min": 8, "reps_max": 12, "reps": 10}, "reps"),  # inside, but not the same statement
                             ({"reps_min": 8, "reps_max": 12, "reps": "15-20"}, "reps"),
                             ({"hold_min": 5, "hold_max": 10, "hold_seconds": 30}, "hold_s"),
                             ({"hold_seconds": 30, "hold_minutes": 1}, "hold_s")):
            with self.subTest(ranges=ranges):
                self.assertWithheld(dose(ranges), name, {"conflicting_statements"}, ranges)

    def test_a_whole_value_outside_a_single_bound_is_a_conflict(self):
        for ranges, name in (({"hold_max": 30, "hold_seconds": 45}, "hold_s"), ({"reps_min": 8, "reps": 5}, "reps"),
                             ({"sets_max": 1, "sets": 2}, "sets"), ({"hold_min": 20, "hold_seconds_max": 10}, "hold_s"),
                             ({"hold_max": 30, "hold_seconds_max": 20}, "hold_s")):
            with self.subTest(ranges=ranges):
                self.assertWithheld(dose(ranges), name, {"conflicting_statements"}, ranges)

    def test_agreeing_statements_are_one_quantity(self):
        d = dose({"reps_min": 8, "reps_max": 12, "reps": "8-12", "hold_seconds": 60, "hold_minutes": 1})
        self.assertEqual((d["reps"], d["hold_s"], d["quantity_limits"], d["quantity_withheld"]),
                         ([8, 12], [60, 60], {}, []))

    def test_a_zero_count_is_not_a_dose(self):
        for ranges, name in (({"sets": 0}, "sets"), ({"reps": 0}, "reps"), ({"reps_min": 0, "reps_max": 0}, "reps"),
                             ({"sets_max": 0}, "sets"), ({"reps": "0"}, "reps")):
            with self.subTest(ranges=ranges):
                self.assertWithheld(dose(ranges), name, {"not_a_positive_quantity"}, ranges)

    def test_flat_values_that_are_not_stored_amounts(self):
        for bad in (True, False, -5, float("nan"), float("inf"), [10], {"a": 1}):
            for key, name in (("sets", "sets"), ("reps", "reps"), ("hold_seconds", "hold_s"), ("hold_minutes", "hold_s")):
                with self.subTest(key=key, bad=bad):
                    self.assertWithheld(dose({key: bad}), name, {"not_a_whole_quantity"}, {key})


class HoldKeysStateTheirUnit(unittest.TestCase):
    def test_keys_the_platform_reads_are_read_or_kept(self):
        self.assertEqual(dose({"hold_minutes": 2})["hold_s"], [120, 120])
        self.assertEqual(dose({"hold_seconds_min": 5, "hold_seconds_max": 10})["hold_s"], [5, 10])
        self.assertEqual(dose({"hold_minutes_min": 1, "hold_minutes_max": 2})["hold_s"], [60, 120])
        self.assertEqual(dose({"hold_seconds": "30-60"})["hold_s"], [30, 60])
        self.assertEqual(dose({"hold_seconds": "30 sec"})["hold_s"], [30, 30])
        self.assertEqual(dose({"hold": "45 sec"})["hold_s"], [45, 45])

    def test_text_whose_unit_contradicts_the_key_is_kept_not_converted(self):
        # ACL_KNEE_EXT_STRETCH_001 as mounted. The platform reads 600-900 seconds; the key says seconds.
        d = dose({"hold_seconds": "10-15 minutes", "sets": 1})
        self.assertIsNone(d["hold_s"])
        self.assertEqual(withheld(d), {("hold_s", "dosage_ranges.hold_seconds", stated(hold_seconds="10-15 minutes"),
                                        "unit_conflicts_with_key")})

    def test_a_bare_number_under_the_bare_hold_key_states_no_unit(self):
        # No stored row has the key. The platform reads seconds; as with `duration`, no unit is assumed here.
        d = dose({"hold": 30})
        self.assertIsNone(d["hold_s"])
        self.assertEqual(withheld(d), {("hold_s", "dosage_ranges.hold", stated(hold=30), "unit_not_stated")})

    def test_no_recognised_key_is_dropped_silently(self):
        keys = {"sets": ("sets", "sets_min", "sets_max"), "reps": ("reps", "reps_min", "reps_max"),
                "hold_s": ("hold", "hold_min", "hold_max", "hold_seconds", "hold_minutes", "hold_seconds_min",
                           "hold_seconds_max", "hold_minutes_min", "hold_minutes_max")}
        for name, family in keys.items():
            for key in family:
                for value in (True, False, -5, 0, float("nan"), float("inf"), "x", [1], {"a": 1}, 12, "", "12-8", "7"):
                    with self.subTest(key=key, value=value):
                        d = dose({key: value})
                        kept = [w for w in d["quantity_withheld"] if w["dimension"] == name]
                        told = d[name] is not None or name in d["quantity_limits"]
                        sentinel = name == "hold_s" and value in (0,) and value is not False
                        if told or sentinel:
                            self.assertEqual(kept, [])
                        else:
                            self.assertEqual(len(kept), 1)
                            self.assertIn(json.dumps(key), kept[0]["text"])
                with self.subTest(key=key, value=None):
                    d = dose({key: None})  # JSON null states nothing
                    self.assertEqual((d[name], d["quantity_limits"], d["quantity_withheld"]), (None, {}, []))


class TextBesideExplicitCountKeys(unittest.TestCase):
    def test_text_is_kept_and_the_explicit_pair_stays(self):
        # Same rule as test_explicit_rep_keys_survive_an_ambiguous_time_statement: text that states no whole
        # quantity is not a competing number. It is kept verbatim beside the pair.
        d = dose({"reps_min": 8, "reps_max": 12, "reps": "as tolerated"})
        self.assertEqual(d["reps"], [8, 12])
        self.assertEqual(withheld(d), {("reps", "dosage_ranges.reps", stated(reps="as tolerated"),
                                        "not_a_whole_quantity")})


class CountKeysBesideATimeInRepsAreKept(unittest.TestCase):
    def test_cleared_count_keys_are_withheld_not_dropped(self):
        # The reviewed E4 rule clears the count when `reps` states a time. The keys it clears are kept verbatim.
        for ranges in ({"reps_min": 1, "reps_max": 1, "reps": "30-60 seconds"}, {"reps_min": 8, "reps": "30 sec"},
                       {"reps_max": 12, "reps": "0 min"}):
            with self.subTest(ranges=ranges):
                d = dose(ranges)
                keys = {k: v for k, v in ranges.items() if k != "reps"}
                self.assertIsNone(d["reps"])
                self.assertEqual(d["quantity_limits"], {})
                self.assertEqual(withheld(d), {("reps", "dosage_ranges.reps_min/reps_max", stated(**keys),
                                                "time_stated_in_reps")})

    def test_a_zero_hold_statement_beside_a_bound_that_contains_it_is_still_no_hold(self):
        d = dose({"hold_seconds": 0, "hold_max": 30})
        self.assertEqual((d["hold_s"], d["quantity_limits"], d["quantity_withheld"]), (None, {}, []))


class OtherReadersOfTheSamePrimitive(unittest.TestCase):
    def test_a_reversed_default_is_not_swapped(self):
        self.assertEqual(explicit_default_bounds({"default_reps": "12-8", "default_sets": "3-1"}), {})
        self.assertEqual(explicit_default_bounds({"default_reps": "8-12", "default_sets": "3"}),
                         {"reps": [8, 12], "sets": [3, 3]})

    def test_a_reversed_frequency_count_is_not_swapped(self):
        self.assertEqual(parse_frequency("3-5x/week")["days_per_week"], [3, 5])
        self.assertIsNone(parse_frequency("5-3x/week")["days_per_week"])
        self.assertIsNone(parse_frequency("3-2x/day")["sessions_per_day"])


if __name__ == "__main__":
    unittest.main()
