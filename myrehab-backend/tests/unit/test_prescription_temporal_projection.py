"""A persisted schedule contains only explicit, complete timing information."""
import pytest

from app.features.plan_generation.infrastructure.plan_writer import _parse_phase_days
from app.services.medication_schedule import resolve_dose_times


@pytest.mark.parametrize("duration", ["4 weeks", "4 недели", "4 hafta", "4 ҳафта"])
def test_four_language_exact_phase_length(duration):
    assert _parse_phase_days(duration) == 28


@pytest.mark.parametrize("duration", ["until reassessment", "", "at least 4 weeks", "4 weeks then reassess", "1 month"])
def test_uncertain_phase_duration_never_becomes_fourteen_days(duration):
    assert _parse_phase_days(duration) is None


@pytest.mark.parametrize("duration,expected", [("Weeks 3-4", 14), ("Недели 3–4", 14), ("Hafta 3–4", 14), ("Ҳафта 3–4", 14), ("Days 3-7", 5), ("1-4 hafta", 28), ("1-4 ҳафта", 28), ("2-4 weeks", 21), ("Week 12", 7)])
def test_explicit_ordinal_span_has_exact_length(duration, expected):
    assert _parse_phase_days(duration) == expected


@pytest.mark.parametrize("slots,frequency", [(["with breakfast"], "once daily"), (["08:00", "after evening meal"], "twice daily"), (None, "once daily"), (None, None), (["before 08:00"], "daily"), (["08:00-10:00"], "daily"), ([], "08:00")])
def test_incomplete_medication_timing_has_no_invented_or_partial_clock_schedule(slots, frequency):
    assert resolve_dose_times(slots, frequency) == []


@pytest.mark.parametrize("value,expected", [("08:00 PM", "20:00"), ("12:00 AM", "00:00"), ("12:00 PM", "12:00"), ("9:30", "09:30")])
def test_explicit_clock_meridiem_is_not_discarded(value, expected):
    assert resolve_dose_times([value], "daily") == [expected]


def test_all_explicit_slots_are_retained():
    assert resolve_dose_times(["08:00", "08:00 PM"], "twice daily") == ["08:00", "20:00"]


def test_scalar_list_requires_only_clocks_and_list_separators():
    assert resolve_dose_times(None, "08:00 and 20:00") == ["08:00", "20:00"]
    assert resolve_dose_times(None, "08:00 and after evening meal") == []


def test_medication_range_is_not_a_phase_ordinal_span():
    from app.services.medication_schedule import parse_course_duration_days
    assert parse_course_duration_days("2-4 weeks") is None
