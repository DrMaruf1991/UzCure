"""resolve_dose_times / extract_clock_slots — a doctor-assigned exact time must
never be downgraded to a default slot (LOSS A).

Root of the bug: when a medication carried its precise time only in the scalar
`time`/`frequency` text ("15:00") and no `dose_times` array, the resolver fed the
string to a dose-COUNT parser, which matched no count, returned 1, and emitted
the 08:00 default — silently discarding the prescribed 15:00. These tests freeze
the fix: exact clocks are honoured; counts alone require clock configuration.
"""

from app.services.medication_schedule import (
    extract_clock_slots,
    resolve_dose_times,
)


class TestExtractClockSlots:
    def test_single_clock(self):
        assert extract_clock_slots("15:00") == ["15:00"]

    def test_zero_pads_hour(self):
        assert extract_clock_slots("9:30") == ["09:30"]

    def test_multiple_clocks_deduped_sorted(self):
        assert extract_clock_slots("take at 20:00 and 08:00, again 08:00") == ["08:00", "20:00"]

    def test_count_text_has_no_clock(self):
        assert extract_clock_slots("3 times daily") == []
        assert extract_clock_slots("BID") == []
        assert extract_clock_slots("every 8 hours") == []

    def test_rejects_out_of_range(self):
        assert extract_clock_slots("25:00") == []
        assert extract_clock_slots("12:75") == []

    def test_empty(self):
        assert extract_clock_slots("") == []
        assert extract_clock_slots(None) == []


class TestResolveDoseTimes:
    def test_explicit_dose_times_win(self):
        assert resolve_dose_times(["07:30", "19:30"], "BID") == ["07:30", "19:30"]

    def test_exact_time_in_frequency_is_honoured_not_downgraded(self):
        # THE regression: "15:00" as the frequency text (the deliver path sets
        # frequency = frequency or time) must resolve to 15:00, not the 08:00
        # default a count-parse would have produced.
        assert resolve_dose_times(None, "15:00") == ["15:00"]

    def test_two_clocks_in_text(self):
        assert resolve_dose_times(None, "08:00 and 20:00") == ["08:00", "20:00"]

    def test_count_frequency_requires_clock_configuration(self):
        assert resolve_dose_times(None, "twice daily") == []
        assert resolve_dose_times(None, "3 times daily") == []
        assert resolve_dose_times(None, "once daily") == []

    def test_empty_schedule_does_not_invent_one_morning_dose(self):
        assert resolve_dose_times(None, None) == []

    def test_explicit_beats_embedded_clock(self):
        # An explicit array is more authoritative than a clock parsed from text.
        assert resolve_dose_times(["06:00"], "15:00") == ["06:00"]
