"""NEW-prescription-time: the ENGINE reads a medicine's timing as structured numbers, never words (B2B item 4).

The author states doses_per_day, interval_days, weekdays, as_needed, course_days and open_course
(entities.MedicationScheduleEntry), each verified by Call 3 as its own claim. The engine's projection
(plan_writer) reads those numbers and exact clock syntax only: `structured_dose_times`,
`punctuated_clock_list`, `structured_timing`, `structured_cadence`.

The host's reminder parser for existing doctor-entered labels (prescription_time's word tables,
medication_schedule) is kept byte-identical to main 39ef600, so host medication rows keep their
reminders exactly as before; it is exempt from the language guard as a host feature and no
plan_generation module calls it (tests/independence/test_host_features_stay_outside_the_engine.py).
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.services.prescription_time import (
    punctuated_clock_list,
    structured_cadence,
    structured_dose_times,
    structured_timing,
)


@pytest.mark.parametrize(
    "label",
    ["twice a day", "once daily", "kuniga 2 marta", "кунига 2 марта", "ежедневно", "every other day",
     "Monday, Thursday", "душанба, пайшанба"],
)
def test_the_engine_reads_no_label_in_any_language(label):
    timing = structured_timing({"frequency": label, "duration": label})
    assert structured_cadence(timing) is None
    assert timing.doses_per_day is None and timing.course_days is None and not timing.as_needed


def test_the_structured_numbers_are_the_cadence():
    assert structured_cadence(structured_timing({"interval_days": 1})) == ("interval", 1)
    assert structured_cadence(structured_timing({"interval_days": 3})) == ("interval", 3)
    assert structured_cadence(structured_timing({"weekdays": [1, 4]})) == ("weekdays", frozenset({0, 3}))
    assert structured_cadence(structured_timing({"as_needed": True, "interval_days": 1})) is None


def test_contradictory_or_out_of_contract_timing_is_not_stated():
    assert structured_cadence(structured_timing({"interval_days": 1, "weekdays": [1]})) is None
    assert structured_timing({"weekdays": [0, 8]}).weekdays == ()
    assert structured_timing({"interval_days": "1"}).interval_days is None
    assert structured_timing({"interval_days": True}).interval_days is None


def test_the_clock_count_is_the_structured_daily_count():
    clocks = ["06:00", "12:00", "18:00", "23:00"]
    assert structured_dose_times(clocks, "four times daily", doses_per_day=4) == clocks
    assert structured_dose_times(clocks, None, doses_per_day=2) == []
    # A label never vetoes clocks on the engine path: "twice daily" beside one clock is not read.
    assert structured_dose_times(["08:00"], "twice daily") == ["08:00"]
    assert structured_dose_times(["08:00", "after lunch"], None) == []


def test_an_engine_clock_list_is_split_on_punctuation_only():
    assert punctuated_clock_list("08:00, 20:00") == ["08:00", "20:00"]
    assert punctuated_clock_list("08:00 and 20:00") == []


def test_the_plan_writer_inputs_are_the_authors_numbers():
    from app.services.medication_schedule import proposed_course_window

    row = {"medication": "m", "frequency": "kuniga ikki marta", "dose_times": ["08:00", "20:00"],
           "doses_per_day": 2, "interval_days": 1, "course_days": 10, "duration": "o‘n kun"}
    timing = structured_timing(row)
    assert structured_dose_times(row["dose_times"], row["frequency"], doses_per_day=timing.doses_per_day) == [
        "08:00", "20:00"]
    start, end = proposed_course_window(datetime(2026, 9, 6, 9, tzinfo=timezone.utc), timing.course_days)
    assert (end - start).days == 9


def test_the_plan_writer_calls_only_the_engine_readers():
    import ast
    from pathlib import Path

    source = Path(__file__).resolve().parents[2] / "app/features/plan_generation/infrastructure/plan_writer.py"
    names = {n.attr if isinstance(n, ast.Attribute) else n.id
             for n in ast.walk(ast.parse(source.read_text(encoding="utf-8")))
             if isinstance(n, (ast.Name, ast.Attribute))}
    assert {"structured_dose_times", "structured_timing", "punctuated_clock_list"} <= names
    assert not names & {"resolve_dose_times", "exact_clock_list", "daily_dose_count", "exact_cadence",
                        "as_needed", "explicit_open_course"}
