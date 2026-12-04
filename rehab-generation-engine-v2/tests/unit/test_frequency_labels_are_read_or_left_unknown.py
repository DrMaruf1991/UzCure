"""Ledger DC-3: a medication cadence is read correctly or left unknown, in every
plan language; it is never misread.

DC-3 (medication cadence): the same prescription was read in English and not in
Russian or Uzbek: "1 раз в сутки", "kuniga ikki marta", the Uzbek Cyrillic PRN
"заруратда". Anything still unread stays unconfigured for the doctor (fail
closed). The reader is app/services/prescription_time.py, which the independence
guard holds as NEW-prescription-time (a four-language word-table reader, strict
xfail, unassigned).

DC-4 (the exercise-frequency label reader) is gone with its word tables
(SPEC-X8): an exercise's cadence is the structured `days_per_week` the author
states, never a label read here. See
tests/unit/test_cadence_is_the_structured_integer_or_not_stated.py.
"""

from __future__ import annotations

import pytest

from app.services.prescription_time import as_needed, daily_dose_count, exact_cadence


# ── DC-3 ─────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("value", "count"),
    [
        ("1 раз в сутки", 1),
        ("три раза в сутки", 3),
        ("2 раза в день", 2),
        ("два раза в день", 2),
        ("kuniga bir marta", 1),
        ("Kuniga ikki marta", 2),
        ("kuniga uch marta", 3),
        ("kuniga toʻrt marta", 4),
        ("кунига икки марта", 2),
        ("кунига тўрт марта", 4),
        ("twice daily", 2),
        ("4 times daily", 4),
    ],
)
def test_a_daily_count_is_read_in_every_plan_language(value, count):
    assert daily_dose_count(value) == count
    assert exact_cadence(value) == ("interval", 1)


@pytest.mark.parametrize("value", ["заруратда", "zaruratda", "zarurat bo'lganda"])
def test_uzbek_as_needed_wording_is_as_needed(value):
    assert as_needed(value) is True


@pytest.mark.parametrize("value", ["1-2 раза в день", "kuniga 1-2 marta", "kuniga bir necha marta", "по возможности"])
def test_ranges_and_conditions_stay_unconfigured(value):
    assert daily_dose_count(value) is None
