"""A day nobody measured is not a day everyone scored zero.

REPRODUCTION (before the fix), doctor_analytics.py:

    pain_map = {row.log_date: float(row.avg_pain or 0.0) for row in pain_rows}
    weekly_pain_avg = [round(pain_map.get(d, 0.0), 2) for d in days]   # no log -> 0.0
    weekly_compliance.append(round(completed / total, 4) if total > 0 else 0.0)  # no tasks -> 0.0
    avg_compliance = sum(weekly_compliance) / len(weekly_compliance)    # divides by empty days

A day on which no patient logged pain was emitted as 0.0, indistinguishable
from every patient reporting no pain. A day with nothing scheduled was emitted
as 0% adherence, indistinguishable from every task being missed. No null and no
denominator, so the information was destroyed on the server before any client
could tell absence from measurement.

The consequence is clinical: a doctor-facing trend on these arrays draws a flat
zero line that reads as "my patients are pain-free this week".

Shape follows the convention this codebase already set in PainTrendResponse --
an optional value carried together with the count of observations behind it
(`sessions_analyzed`) -- rather than a new vocabulary.

The sharpest risk in this change is the opposite error, so it is asserted
first: a patient who genuinely reports 0 pain, or a day where every scheduled
task was genuinely missed, must NOT be erased into absence.
"""
from datetime import date, timedelta

from app.api.endpoints import doctor_analytics as da

DAYS = [date(2026, 9, 1) + timedelta(days=i) for i in range(7)]


class TestAGenuineZeroSurvives:
    """The failure mode this fix could introduce, checked before the fix itself."""

    def test_a_reported_pain_of_zero_is_a_measurement_not_an_absence(self):
        out = da.daily_value_series(DAYS, {DAYS[1]: 0.0}, ndigits=2)
        assert out[1] == 0.0, "a patient reporting no pain is data, not absence"
        assert out[0] is None and out[2] is None

    def test_every_task_missed_is_zero_adherence_not_absence(self):
        out = da.daily_ratio_series(DAYS[:1], {DAYS[0]: (5, 0)})
        assert out == [0.0], "tasks existed and none were done -- that is a real 0%"

    def test_a_genuine_zero_still_counts_toward_the_average(self):
        assert da.mean_of_measured([0.0, 1.0]) == 0.5


class TestAbsenceIsNull:
    def test_pain_is_null_on_a_day_nobody_logged(self):
        out = da.daily_value_series(DAYS, {DAYS[0]: 6.0, DAYS[3]: 4.0}, ndigits=2)
        assert out[0] == 6.0 and out[3] == 4.0
        assert [out[i] for i in (1, 2, 4, 5, 6)] == [None] * 5

    def test_adherence_is_null_when_nothing_was_scheduled(self):
        out = da.daily_ratio_series(DAYS[:3], {DAYS[0]: (4, 2), DAYS[2]: (0, 0)})
        assert out[0] == 0.5
        assert out[1] is None, "no tasks scheduled is not 0% adherence"
        assert out[2] is None, "an explicit zero-task day is not 0% adherence"


class TestAveragesIgnoreDaysWithNoData:
    def test_the_average_is_taken_over_measured_days_only(self):
        """Dividing by every day drags a real average toward zero."""
        assert da.mean_of_measured([0.5, None, None, 1.0]) == 0.75

    def test_the_average_of_nothing_is_none_not_zero(self):
        assert da.mean_of_measured([None, None]) is None
