"""DC-8 / DC-9: one malformed dose time makes the schedule pending configuration, never a partial or
invented one; the helpers that invented clock times are gone.

DC-8 (pinned): `resolve_dose_times` returns [] when any explicit slot is not an exact clock -- by
design (DD-1): keeping only the clock subset would silently omit a dose, so the medication waits for
the doctor's configuration and the narrative fields stay for review. DC-9: the count/default-slot
helpers had no caller anywhere (engine and host 6a240767) and invented times.
"""
import app.services.medication_schedule as schedule


def test_one_malformed_time_leaves_the_schedule_pending_not_partial():
    assert schedule.resolve_dose_times(["08:00", "after lunch"], "2 times daily") == []
    assert schedule.resolve_dose_times(["08:00", "25:99"], None) == []


def test_a_complete_exact_schedule_is_kept():
    assert schedule.resolve_dose_times(["20:00", "08:00"], "2 times daily") == ["08:00", "20:00"]


def test_no_helper_invents_clock_times():
    for name in ("parse_frequency_to_times_per_day", "default_slots_for", "_DEFAULT_SLOTS", "_NUM_WORD", "_is_valid_slot"):
        assert not hasattr(schedule, name), name
