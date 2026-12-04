"""Conservative parse of a medication course `duration` -> days (or None).

Exact bare day/week counts are projected; calendar months and qualified prose
remain unknown and require clinical calendar configuration when scheduling.
"""

from __future__ import annotations

import pytest

from app.services.medication_schedule import parse_course_duration_days


@pytest.mark.parametrize(
    "text,expected",
    [
        ("7 days", 7),
        ("7 day", 7),
        ("10 days", 10),
        ("2 weeks", 14),
        ("1 week", 7),
        # multilingual finite
        ("7 kun", 7),  # uz
        ("2 hafta", 14),  # uz weeks
        ("7 дней", 7),  # ru
        ("2 недели", 14),  # ru weeks
    ],
)
def test_finite_courses_parse(text, expected):
    assert parse_course_duration_days(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        None,
        "",
        "1 month",
        "3 months",
        "Ongoing",
        "Long-term",
        "chronic",
        "As needed",
        "PRN",
        "Until pain < 3/10",
        "Until symptoms resolve",
        "7 days then reassess",  # qualifier -> unbounded (may continue)
        "10 days minimum",
        "2 weeks or longer",
        "davomiy",  # uz "ongoing"
        "постоянно",  # ru "ongoing"
        "по необходимости",  # ru "as needed"
        "as directed",  # unparseable
        "take with food",  # no duration
        "0 days",  # degenerate -> unbounded, not a zero-day course
    ],
)
def test_indefinite_or_unparseable_has_no_invented_day_count(text):
    assert parse_course_duration_days(text) is None
