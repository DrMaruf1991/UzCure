"""Medication dose-time scheduling.

Projects only complete explicit clocks into dose slots. Narrative timing and
frequency counts require clinical schedule configuration; they never supply
invented clock times. Also exposes today's slot and due-window helpers.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Iterable, Literal, Optional

from app.services.prescription_time import (
    as_needed,
    daily_dose_count,
    exact_cadence,
    exact_clock,
    exact_clock_list,
    exact_duration_days,
    explicit_open_course,
)

# Local clinic timezone (Uzbekistan: GMT+5, no DST).
CLINIC_TZ = timezone(timedelta(hours=5))

# Dose-slot timing (config-driven; example defaults lead=15, grace=15):
#   slot - LEAD  → first "soon" reminder fires (intake not open yet)
#   slot         → intake window opens, "take now" reminder fires
#   slot + GRACE → intake window closes; past it the dose is "missed"
# Intake window is exactly [slot, slot + GRACE]; no pre-take (PRE = 0).
from app.core.config import settings  # noqa: E402

REMINDER_LEAD_MIN = settings.MED_REMINDER_LEAD_MIN
DOSE_GRACE_MIN = settings.MED_DOSE_GRACE_MIN
PRE_WINDOW_MIN = 0
POST_WINDOW_MIN = DOSE_GRACE_MIN
MISSED_AFTER_MIN = DOSE_GRACE_MIN


# DC-9: the helpers that turned free text into a dose count and the count into
# canonical clock times (parse_frequency_to_times_per_day, default_slots_for,
# _DEFAULT_SLOTS, _NUM_WORD) and the unused _is_valid_slot had no caller in the
# engine or the host. They invented clock times ("twice" -> 08:00 and 20:00;
# anything unrecognised -> once daily), which resolve_dose_times exists never to
# do, so they were removed rather than left for a future caller.


_CLOCK_RE = re.compile(
    r"(?<![\d:])([0-9]{1,2}:[0-9]{2}(?:\s*[ap]\.?m\.?)?)(?![\d:])", re.IGNORECASE
)


def extract_clock_slots(text: Optional[str]) -> list[str]:
    """Pull explicit HH:MM clock times out of a free-text string.

    A doctor or the LLM sometimes expresses the precise dose time in the scalar
    `time` field or inside `frequency` ("15:00", "08:00 and 20:00") rather than
    in the `dose_times` array. Those exact clocks are authoritative and MUST be
    honoured — the old resolve path fed such a string to a count parser, which
    matched no dose count and silently downgraded e.g. 15:00 to the 08:00
    default. Returns the normalised, de-duplicated, sorted valid slots.
    """
    if not text:
        return []
    out: list[str] = []
    for expression in _CLOCK_RE.findall(text):
        slot = exact_clock(expression)
        if slot is not None:
            out.append(slot)
    return sorted(set(out))


def resolve_dose_times(
    explicit: Optional[Iterable[str]],
    frequency: Optional[str],
) -> list[str]:
    """Return an entirely explicit clock schedule, or [] pending configuration.

    A count is not a clock. Mixed exact/narrative slots are not a complete
    schedule: keeping only their clock subset would silently omit doses.
    An explicit empty array remains empty and does not trigger a fallback.
    Callers must retain the original narrative fields for clinician review.
    """
    if explicit is not None:
        if isinstance(explicit, (str, bytes)):
            return []
        slots = [exact_clock(slot) for slot in explicit]
        resolved = sorted(set(slots)) if slots and all(slot is not None for slot in slots) else []
    else:
        resolved = exact_clock_list(frequency)
    count = daily_dose_count(frequency)
    if count is not None and len(resolved) != count:
        return []
    return resolved


def slot_to_datetime(slot: str, day: date) -> datetime:
    """Combine a HH:MM slot with a calendar day in CLINIC_TZ."""
    hh, mm = int(slot[:2]), int(slot[3:])
    return datetime.combine(day, time(hh, mm), tzinfo=CLINIC_TZ)


MedicationSlotStatus = Literal["taken", "skipped", "missed", "due", "future"]


def slot_status(
    slot: str,
    day: date,
    now: Optional[datetime] = None,
    *,
    already_taken: bool = False,
    already_skipped: bool = False,
) -> MedicationSlotStatus:
    """Return one of: 'future' | 'due' | 'missed' | 'taken' | 'skipped'.

    'due'     — patient may click the button (slot − PRE ≤ now ≤ slot + POST)
    'missed'  — slot window passed without intake
    'future'  — too early; clicking is rejected
    'skipped' — patient deliberately skipped this dose
    """
    if already_taken:
        return "taken"
    if already_skipped:
        return "skipped"
    current = (now or datetime.now(CLINIC_TZ)).astimezone(CLINIC_TZ)
    target = slot_to_datetime(slot, day)
    if current < target - timedelta(minutes=PRE_WINDOW_MIN):
        return "future"
    if current > target + timedelta(minutes=MISSED_AFTER_MIN):
        return "missed"
    return "due"


def slot_local_date(now: Optional[datetime] = None) -> date:
    """Today in the clinic timezone (for daily slot accounting)."""
    current = (now or datetime.now(CLINIC_TZ)).astimezone(CLINIC_TZ)
    return current.date()


def parse_course_duration_days(duration: Optional[str]) -> Optional[int]:
    """Project only exact day/week lengths; unknown is not a 30-day month.

    The original duration remains in encrypted schedule_source_json. A finite
    or qualified duration without a known projection requires explicit calendar
    configuration before reminders or intake slots become actionable.
    """
    return exact_duration_days(duration)


def reanchor_course_window(
    old_start: Optional[date | datetime], end_date: Optional[date | datetime], now: date | datetime
) -> tuple[Optional[date], Optional[date]]:
    """Shift a medication's ``[start_date, end_date]`` window so it STARTS on the
    clinic day of ``now``, PRESERVING its length in days. Used at reconciliation:
    the AI proposed the med earlier (its creation anchor), but the course
    actually begins when the doctor activates it. A bounded course confirmed days
    late still gets its full remaining length; an unbounded course (``end_date``
    is None) simply starts today.

    The bounds are calendar dates (the columns are DATE, register DD-1). A
    datetime argument is read on the clinic calendar; a naive one is taken as
    clinic-local. A missing start leaves the window unanchored."""
    start = _as_local_date(old_start)
    end = _as_local_date(end_date)
    if start is None:
        return None, end
    new_start = _as_local_date(now)
    new_end = end + (new_start - start) if end is not None else None
    return new_start, new_end


def proposed_course_window(
    now: datetime, course_days: Optional[int]
) -> tuple[date, Optional[date]]:
    """The inclusive calendar window of a course proposed at ``now``.

    ``course_days`` comes only from the record's own duration
    (``parse_course_duration_days``); None means the record states no exact
    length and the end stays open for clinician configuration. Day 1 is the
    clinic's calendar day of ``now``, so a seven-day course covers offsets 0..6.
    """
    start = _as_local_date(now)
    end = start + timedelta(days=course_days - 1) if course_days else None
    return start, end


def _as_local_date(value: Any) -> Optional[date]:
    """Coerce a stored date/datetime bound to a clinic-local calendar date."""
    if value is None:
        return None
    if isinstance(value, datetime):
        # Compare on the clinic calendar so a UTC-stored bound doesn't shift a day.
        v = value.astimezone(CLINIC_TZ) if value.tzinfo else value
        return v.date()
    if isinstance(value, date):
        return value
    return None


def _structured_source_timing(med: Any):
    """The reviewed structured timing kept in schedule_source_json, unless a doctor
    later configured the frequency (that newer explicit choice is the authority)."""
    from app.services.prescription_time import TIMING_FIELDS, structured_timing

    document = getattr(med, "schedule_source_json", None)
    if not isinstance(document, dict) or not isinstance(document.get("source"), dict):
        return None
    if any(
        isinstance(row, dict) and isinstance(row.get("changes"), dict) and "frequency" in row["changes"]
        for row in document.get("configurations") or []
    ):
        return None
    source = document["source"]
    if not any(name in source for name in TIMING_FIELDS):
        return None  # a legacy row states no structured timing: its wording stays the reader
    return structured_timing(source)


def _medication_cadence(med: Any):
    # BLK-1 (2026-10-10): the structured cadence the doctor reviewed is the operative
    # schedule; the free-text frequency is provenance once structured fields exist.
    timing = _structured_source_timing(med)
    if timing is not None:
        from app.services.prescription_time import structured_cadence

        return structured_cadence(timing)  # None (as-needed / contradictory / unstated) schedules nothing
    cadence = exact_cadence(getattr(med, "frequency", None))
    count = getattr(med, "days_per_week", None)
    if count is not None and count != 7:
        # A cardinality neither selects weekdays nor overrides a conflicting
        # explicit daily cadence. Only named days can prove this constraint.
        if cadence is None or cadence[0] != "weekdays" or len(cadence[1]) != count:
            return None
    return cadence


def medication_runs_on(med: Any, on_date: date) -> bool:
    """Schedule only proven calendar dates, never a guessed daily/weekly dose."""
    cadence = _medication_cadence(med)
    if cadence is None:
        return False
    kind, value = cadence
    if kind == "weekdays":
        return on_date.weekday() in value
    if value == 1:
        return True
    anchor = _as_local_date(getattr(med, "start_date", None))
    return anchor is not None and on_date >= anchor and (on_date - anchor).days % value == 0


def medication_is_as_needed(med: Any) -> bool:
    """A PRN medication: taken on a condition, so it has no clock to configure.

    Explicit clocks win. A record that says both "as needed" and "08:00, 20:00"
    is a scheduled course whose label is loose, and the written times are the
    more specific statement.
    """
    if resolve_dose_times(getattr(med, "dose_times", None), getattr(med, "frequency", None)):
        return False
    timing = _structured_source_timing(med)
    if timing is not None:
        return timing.as_needed
    return as_needed(getattr(med, "frequency", None))


def medication_schedule_requires_configuration(med: Any) -> bool:
    """Expose missing clock/cadence/interval anchor instead of hiding no doses."""
    if medication_course_requires_configuration(med):
        return True
    if medication_is_as_needed(med):
        # Nothing to configure. `medication_runs_on` still returns False (PRN has
        # no cadence), so this schedules no dose and fires no reminder -- it only
        # stops the patient's screen demanding times that will never exist.
        return False
    if not resolve_dose_times(getattr(med, "dose_times", None), getattr(med, "frequency", None)):
        return True
    cadence = _medication_cadence(med)
    if cadence is None:
        return True
    return (
        cadence[0] == "interval"
        and cadence[1] != 1
        and _as_local_date(getattr(med, "start_date", None)) is None
    )


def medication_slots_on(med: Any, on_date: date) -> list[str]:
    """One calendar gate for reminders, patient Today and intake validation."""
    if (
        medication_schedule_requires_configuration(med)
        or not medication_active_on(med, on_date)
        or not medication_runs_on(med, on_date)
    ):
        return []
    return resolve_dose_times(getattr(med, "dose_times", None), getattr(med, "frequency", None))


def medication_course_requires_configuration(med: Any) -> bool:
    """A known unprojectable source duration cannot become an endless course."""
    source = getattr(med, "schedule_source_json", None)
    if not isinstance(source, dict) or not isinstance(source.get("source"), dict):
        return False  # Legacy rows carry no original duration; do not invent one.
    configurations = source.get("configurations") or []
    if any(
        isinstance(row, dict) and row.get("course_configured") is True for row in configurations
    ):
        return False
    duration = source["source"].get("duration")
    if not duration:
        return False
    return exact_duration_days(duration) is None and not explicit_open_course(duration)


def configure_medication_schedule(med: Any, changes: dict[str, Any], *, doctor_id: int) -> None:
    """Apply explicit doctor scheduling choices, preserving the original source.

    This function is called only behind verified-doctor assignment guards. A
    date bound or an explicit open-course decision can resolve an unprojectable
    original duration; editing prose notes cannot erase that unresolved state.
    """
    from copy import deepcopy

    document = deepcopy(getattr(med, "schedule_source_json", None))
    if not isinstance(document, dict):
        document = {
            "version": 1,
            "source": {
                key: deepcopy(getattr(med, key, None))
                for key in ("dose_times", "frequency", "notes")
            },
            "configurations": [],
        }
    old_start = getattr(med, "start_date", None)
    # The columns hold clinic calendar days (DATE): an API datetime is read on
    # the clinic calendar before it is compared or stored (register DD-1).
    start = _as_local_date(changes.get("start_date", old_start))
    end = _as_local_date(changes.get("end_date", getattr(med, "end_date", None)))
    ongoing = changes.get("course_is_ongoing")
    if ongoing is True:
        if changes.get("end_date") is not None:
            raise ValueError("Choose either an end date or an ongoing course.")
        end = None
    elif ongoing is False and end is None:
        raise ValueError("A finite medication course requires an explicit end date.")
    if "end_date" in changes and end is None and ongoing is not True:
        raise ValueError("Clearing the end date requires an explicit ongoing-course decision.")
    if "start_date" in changes and start is None:
        raise ValueError("A configured medication start date cannot be empty.")
    if "start_date" in changes and "end_date" not in changes and ongoing is not True:
        _, end = reanchor_course_window(old_start, end, start)
    if end is not None and (start is None or end < start):
        raise ValueError("The medication end date must not precede its explicit start date.")
    if "frequency" in changes:
        med.frequency = changes["frequency"] or None
    if "dose_times" in changes:
        med.dose_times = resolve_dose_times(changes["dose_times"], med.frequency)
    if "start_date" in changes:
        med.start_date = start
    if "end_date" in changes or ongoing is True or "start_date" in changes:
        med.end_date = end
    if not changes:
        return
    record = {
        "doctor_id": doctor_id,
        "at": datetime.now(timezone.utc).isoformat(),
        "changes": {
            k: v.isoformat() if isinstance(v, (date, datetime)) else v for k, v in changes.items()
        },
    }
    if changes.get("end_date") is not None or ongoing is True:
        record["course_configured"] = True
    document.setdefault("configurations", []).append(record)
    med.schedule_source_json = document


def activate_medication_course(med: Any, now: datetime) -> None:
    """Anchor a pending proposal without moving explicitly configured dates."""
    document = getattr(med, "schedule_source_json", None)
    history = document.get("configurations", []) if isinstance(document, dict) else []
    changed_fields = {
        key for row in history if isinstance(row, dict) for key in (row.get("changes") or {})
    }
    if "start_date" in changed_fields:
        return
    today = _as_local_date(now)
    if "end_date" in changed_fields or "course_is_ongoing" in changed_fields:
        # An absolute doctor-configured end date is not an offset to shift.
        med.start_date = today
        return
    old_start = getattr(med, "start_date", None)
    med.start_date, med.end_date = reanchor_course_window(
        old_start, getattr(med, "end_date", None), now
    )
    if old_start is None:
        med.start_date = today


def medication_active_on(med: Any, on_date: date) -> bool:
    """True if ``med`` should generate a dose reminder on clinic-local ``on_date``.

    The reminder + missed-dose jobs previously gated ONLY on ``is_active`` and
    never read the medication's ``start_date`` / ``end_date`` window — so a course
    with a future start (not begun) or a past end (already finished) would still be
    prompted. This is the single window predicate both jobs apply. Either bound may
    be NULL (open-ended); the window is inclusive of both endpoints. Fail-safe: an
    unparseable/absent bound is treated as open (never suppresses a reminder for a
    genuinely-active med).
    """
    if not getattr(med, "is_active", False):
        return False
    start = _as_local_date(getattr(med, "start_date", None))
    if start is not None and on_date < start:
        return False
    end = _as_local_date(getattr(med, "end_date", None))
    if end is not None and on_date > end:
        return False
    return True
