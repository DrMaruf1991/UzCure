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

# Default slot windows by daily dose count.
_DEFAULT_SLOTS: dict[int, list[str]] = {
    1: ["08:00"],
    2: ["08:00", "20:00"],
    3: ["08:00", "14:00", "20:00"],
    4: ["08:00", "12:00", "16:00", "22:00"],
    5: ["07:00", "11:00", "15:00", "19:00", "23:00"],
    6: ["06:00", "10:00", "14:00", "18:00", "22:00", "02:00"],
}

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


_NUM_WORD = {
    "once": 1,
    "twice": 2,
    "thrice": 3,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "bir": 1,
    "ikki": 2,
    "uch": 3,
    "to'rt": 4,
    "tort": 4,
    "besh": 5,
    "olti": 6,
    "olty": 6,
    "odin": 1,
    "dva": 2,
    "tri": 3,
    "chetyre": 4,
    "pyat": 5,
    "shest": 6,
}


def parse_frequency_to_times_per_day(frequency: Optional[str]) -> int:
    """Best-effort parse: free-text 'frequency' → times per day (1–6).

    Falls back to 1 if nothing recognisable.
    """
    if not frequency:
        return 1
    f = frequency.strip().lower()

    every_match = re.search(r"(?:every|har|каждые)\s+(\d+)\s*(?:h|hour|soat|час)", f)
    if every_match:
        hours = int(every_match.group(1))
        if 1 <= hours <= 24:
            return max(1, min(6, 24 // hours))

    digit_match = re.search(r"(\d+)\s*(?:x|×|times?|maxal|mahal|marta|raz|раз)", f)
    if digit_match:
        n = int(digit_match.group(1))
        return max(1, min(6, n))

    for word, count in _NUM_WORD.items():
        if re.search(rf"\b{re.escape(word)}\b", f):
            return max(1, min(6, count))

    if "daily" in f or "har kuni" in f or "ежедневно" in f or "kunda" in f:
        return 1

    return 1


def default_slots_for(times_per_day: int) -> list[str]:
    """Return canonical default HH:MM slot list for a dose count."""
    n = max(1, min(6, int(times_per_day)))
    return list(_DEFAULT_SLOTS[n])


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


def _is_valid_slot(slot: str) -> bool:
    if not slot or len(slot) != 5 or slot[2] != ":":
        return False
    try:
        hh, mm = int(slot[:2]), int(slot[3:])
        return 0 <= hh < 24 and 0 <= mm < 60
    except ValueError:
        return False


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
    old_start: Optional[datetime], end_date: Optional[datetime], now: datetime
) -> tuple[Optional[datetime], Optional[datetime]]:
    """Shift a medication's ``[start_date, end_date]`` window so it STARTS at
    ``now``, PRESERVING its length. Used at reconciliation: the AI proposed the med
    earlier (its creation anchor), but the course actually begins when the doctor
    activates it. A bounded course confirmed days late still gets its full remaining
    length; an unbounded course (``end_date`` is None) simply starts today. Returns
    ``(new_start, new_end)``; naive stored datetimes are treated as UTC."""

    def _aware(dt: Optional[datetime]) -> Optional[datetime]:
        if dt is None:
            return None
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

    os = _aware(old_start)
    if os is None:
        return old_start, end_date
    e = _aware(end_date)
    new_end = e + (now - os) if e is not None else None
    return now, new_end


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


def _medication_cadence(med: Any):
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
    start = changes.get("start_date", old_start)
    end = changes.get("end_date", getattr(med, "end_date", None))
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
    if end is not None and (start is None or _as_local_date(end) < _as_local_date(start)):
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
    if "end_date" in changed_fields or "course_is_ongoing" in changed_fields:
        # An absolute doctor-configured end date is not an offset to shift.
        med.start_date = now
        return
    old_start = getattr(med, "start_date", None)
    med.start_date, med.end_date = reanchor_course_window(
        old_start, getattr(med, "end_date", None), now
    )
    if old_start is None:
        med.start_date = now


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
