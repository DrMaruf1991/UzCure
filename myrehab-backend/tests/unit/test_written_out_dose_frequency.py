"""A frequency written in words is the same prescription as its abbreviation.

`_DAILY_COUNTS` carried `qid` but not "four times daily", and the numeric
fallback wanted a digit, so a four-times-daily analgesic resolved to no daily
count.  That cascades: `exact_cadence` decides a medication is due today only
if it can read a daily count, so the drug left the patient's day entirely --
measured on the live API, Paracetamol 1g four times daily produced zero slots
while its own `dose_times` listed four clocks.
"""

from app.services.medication_schedule import resolve_dose_times
from app.services.prescription_time import daily_dose_count, exact_cadence


def test_written_out_counts_match_their_abbreviations():
    assert daily_dose_count("four times daily") == daily_dose_count("qid") == 4
    assert daily_dose_count("four times a day") == 4
    assert daily_dose_count("five times daily") == 5


def test_a_time_of_day_qualifier_does_not_erase_the_count():
    assert daily_dose_count("once daily at night") == 1
    assert daily_dose_count("twice daily in the morning") == 2


def test_an_unreadable_frequency_still_refuses_to_guess():
    for value in ("as needed", "prn", "when required", "one to two times daily", None, ""):
        assert daily_dose_count(value) is None, value


def test_a_four_times_daily_drug_keeps_the_clocks_it_was_given():
    clocks = ["06:00", "12:00", "18:00", "23:00"]
    assert resolve_dose_times(clocks, "four times daily") == clocks
    assert exact_cadence("four times daily") == ("interval", 1)
    assert exact_cadence("once daily at night") == ("interval", 1)
