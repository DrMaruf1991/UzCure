"""A doctor's medication edit keeps one schedule: the structured fields.

THE DEFECT (independent audit ASTRA-02 / ASTRA-R4-01, 2026-10-09). A medicine
row carries its schedule twice: patient-readable labels in the plan's language
(`time`, `frequency`, `duration`) and the structured fields the engine reads
(`dose_times`, `doses_per_day`, `interval_days`, `weekdays`, `as_needed`,
`course_days`, `open_course`; domain/entities.py MedicationScheduleEntry,
services/prescription_time.structured_timing). The calendar never reads a
label. The edit route accepted any row the model accepted, so a doctor who
changed "7 days" to "14 days" saved a row whose structured course was still
seven days, and nothing asked whether that was meant. The web editor also
turned an absent `dose_times` into `[]` on an unrelated save, which silently
switched off the legacy fallback to the `time` clock (plan_writer
`_write_ai_medication_proposals`: absent -> read `time`; `[]` -> no clocks).

THE CONTRACT, ENFORCED HERE ON THE EDIT ROUTE:

1. A row whose schedule is exactly a row the doctor reviewed (same medicine,
   every timing key present or absent alike) needs nothing. An unrelated edit
   never forces a clinical decision.
2. Any other row - a changed label, a changed structured value, an absent
   field made empty, a renamed or new medicine - is saved only when the edit
   names it in `plan_metadata.medication_timing_confirmed`: the doctor's
   statement that the structured fields, as sent, are the schedule the labels
   describe. The server never reads a schedule out of a label to decide that;
   unknown stays unknown (NULL / absent), and only the doctor reconciles.
3. A changed row whose structured fields contradict each other in the
   engine's own reading is refused by field path whatever is confirmed: it
   would schedule nothing (prescription_time.structured_cadence /
   structured_dose_times) while the doctor believes it schedules something.

4. (ASTRA-02 run5) The wording keys are provenance, never operative. An
   edit can never rewrite them: a changed row's `time`/`frequency`/`duration`
   must be exactly the wording of a reviewed row (carried as provenance) or
   empty (a new medicine). Displays render the schedule from the structured
   fields. A confirmation can no longer make contradictory wording
   "consistent"; it was an assertion, not agreement.
5. (ASTRA-02 run5) A changed row whose schedule cannot be read from its
   structured fields alone (no cadence, no dose count/clocks, no course) is
   unresolved and refused (MEDICATION_TIMING_UNCONFIRMED by field path); the
   server never infers it from words and never invents a value.
6. (ASTRA-R5-01) A changed row's timing values must have exactly the types
   prescription_time.structured_timing reads; "2", "true", 14.0, ["1"] are
   refused by field path instead of being stored and then read as unstated.
   Absent, null and an empty list stay distinct and are accepted as stated.

The confirmation flag is consumed, never stored as plan content; the edit
records who confirmed which row in `__meta.medication_timing_confirmations`.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Mapping

from ..domain.approval_refusals import ApprovalRefusal
from ..domain.errors import JobNotApprovable

MEDICATION_TIMING_CONFIRMATION_FLAG = "medication_timing_confirmed"
LABEL_KEYS = ("time", "frequency", "duration")
STRUCTURED_KEYS = (
    "dose_times",
    "doses_per_day",
    "interval_days",
    "weekdays",
    "as_needed",
    "course_days",
    "open_course",
)
TIMING_KEYS = LABEL_KEYS + STRUCTURED_KEYS
_ROW_PATH = re.compile(r"^medication_schedule\.(0|[1-9][0-9]{0,2})$")
_ABSENT = {"__absent__": True}


def _rows(plan: Any) -> list[Any]:
    rows = plan.get("medication_schedule") if isinstance(plan, Mapping) else None
    return rows if isinstance(rows, list) else []


def schedule_signature(row: Any) -> str:
    """The medicine and every timing key exactly as stored; absent is not empty."""
    if not isinstance(row, Mapping):
        return json.dumps({"__not_a_row__": row}, sort_keys=True, default=str)
    return json.dumps(
        {
            "medication": row.get("medication", _ABSENT),
            **{key: row[key] if key in row else _ABSENT for key in TIMING_KEYS},
        },
        sort_keys=True,
        ensure_ascii=False,
        default=str,
    )


def confirmed_paths(edited: Any) -> set[str]:
    metadata = edited.get("plan_metadata") if isinstance(edited, Mapping) else None
    value = metadata.get(MEDICATION_TIMING_CONFIRMATION_FLAG) if isinstance(metadata, Mapping) else None
    if not isinstance(value, list):
        return set()
    return {path for path in value if isinstance(path, str) and _ROW_PATH.fullmatch(path)}


def changed_schedule_rows(reviewed: Any, edited: Any) -> list[int]:
    """Indexes of edited rows whose schedule is not one the doctor reviewed."""
    remaining = Counter(schedule_signature(row) for row in _rows(reviewed))
    changed: list[int] = []
    for index, row in enumerate(_rows(edited)):
        signature = schedule_signature(row)
        if remaining[signature] > 0:
            remaining[signature] -= 1
            continue
        changed.append(index)
    return changed


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _canonical_count(value: Any, name: str) -> bool:
    from app.services.prescription_time import _BOUNDS

    low, high = _BOUNDS[name]
    return value is None or (isinstance(value, int) and not isinstance(value, bool) and low <= value <= high)


def timing_type_errors(row: Any) -> list[str]:
    """Structured timing keys whose value is not the canonical type the scheduler reads.

    Mirrors prescription_time.structured_timing exactly, refusing instead of
    reading a non-canonical value as "not stated". Absent and null are stated
    absence; an empty list is a stated empty list.
    """
    if not isinstance(row, Mapping):
        return []
    bad: list[str] = []
    for name in ("doses_per_day", "interval_days", "course_days"):
        if name in row and not _canonical_count(row[name], name):
            bad.append(name)
    for name in ("as_needed", "open_course"):
        if name in row and row[name] is not None and not isinstance(row[name], bool):
            bad.append(name)
    if "weekdays" in row and row["weekdays"] is not None:
        days = row["weekdays"]
        if not (
            isinstance(days, list)
            and all(isinstance(d, int) and not isinstance(d, bool) and 1 <= d <= 7 for d in days)
            and len(set(days)) == len(days)
        ):
            bad.append("weekdays")
    if "dose_times" in row and row["dose_times"] is not None:
        times = row["dose_times"]
        if not (isinstance(times, list) and all(isinstance(t, str) for t in times) and len(set(times)) == len(times)):
            bad.append("dose_times")
    return bad


def _wording(row: Any) -> tuple:
    return tuple(row.get(key) if isinstance(row, Mapping) else None for key in LABEL_KEYS)


def wording_edits(reviewed: Any, row: Any) -> list[str]:
    """Wording keys of a changed row that are neither reviewed provenance nor empty."""
    if not isinstance(row, Mapping):
        return []
    blank = all(row.get(key) in (None, "") for key in LABEL_KEYS)
    if blank:
        return []
    provenance = [_wording(old) for old in _rows(reviewed)]
    if _wording(row) in provenance:
        return []
    # Name the keys that differ from the closest reviewed wording (same medicine first).
    same = [old for old in _rows(reviewed) if isinstance(old, Mapping) and old.get("medication") == row.get("medication")]
    base = same[0] if same else {}
    return [key for key in LABEL_KEYS if row.get(key) not in (None, "") and row.get(key) != base.get(key)] or [
        key for key in LABEL_KEYS if row.get(key) not in (None, "")
    ]


def unresolved_schedule(row: Any) -> list[str]:
    """Structured keys a changed row lacks for its schedule to be read without words."""
    if not isinstance(row, Mapping):
        return []
    from app.services.prescription_time import structured_cadence, structured_timing

    timing = structured_timing(row)
    missing: list[str] = []
    if not timing.as_needed:
        if structured_cadence(timing) is None:
            missing.append("interval_days")
        times = row.get("dose_times")
        if not (isinstance(times, list) and times) and timing.doses_per_day is None:
            missing.append("dose_times")
    if timing.course_days is None and not timing.open_course:
        missing.append("course_days")
    return missing


def timing_contradictions(row: Any) -> list[str]:
    """Fields of one row the engine's own reading cannot schedule together.

    Each rule is the engine's, not a reading of words:
    - doses_per_day and an explicit clock list of another length schedule no
      clock (prescription_time.structured_dose_times);
    - as-needed has no cadence, so an interval or weekdays beside it are not
      read (structured_cadence);
    - weekdays and an interval together schedule nothing (structured_cadence);
    - an open course has no length (MedicationScheduleEntry.course_days).
    """
    if not isinstance(row, Mapping):
        return []
    bad: list[str] = []
    times = row.get("dose_times")
    per_day = _count(row.get("doses_per_day"))
    if isinstance(times, list) and times and per_day is not None and len(set(times)) != per_day:
        bad.append("dose_times")
    weekdays = row.get("weekdays")
    has_weekdays = isinstance(weekdays, list) and bool(weekdays)
    has_interval = row.get("interval_days") is not None
    if row.get("as_needed") is True:
        if has_interval:
            bad.append("interval_days")
        if has_weekdays:
            bad.append("weekdays")
    elif has_weekdays and has_interval:
        bad.append("interval_days")
    if row.get("open_course") is True and row.get("course_days") is not None:
        bad.append("course_days")
    return bad


def require_reconciled_medication_timing(reviewed: Any, edited: Any) -> list[int]:
    """Refuse an edit whose changed medicine schedule is contradictory or unconfirmed.

    Returns the changed row indexes (all confirmed) for the edit's record.
    """
    changed = changed_schedule_rows(reviewed, edited)
    rows = _rows(edited)
    contradictory = [
        f"medication_schedule.{index}.{field}"
        for index in changed
        for field in dict.fromkeys(
            timing_type_errors(rows[index]) + wording_edits(reviewed, rows[index]) + timing_contradictions(rows[index])
        )
    ]
    if contradictory:
        raise JobNotApprovable(
            "A medicine's schedule fields contradict each other; correct them.",
            reason=ApprovalRefusal.MEDICATION_TIMING_CONTRADICTORY,
            details={"paths": contradictory},
        )
    unresolved = [
        f"medication_schedule.{index}.{field}" for index in changed for field in unresolved_schedule(rows[index])
    ]
    if unresolved:
        raise JobNotApprovable(
            "A medicine's schedule cannot be read from its structured fields; state them.",
            reason=ApprovalRefusal.MEDICATION_TIMING_UNCONFIRMED,
            details={"paths": unresolved},
        )
    confirmed = confirmed_paths(edited)
    unconfirmed = [f"medication_schedule.{index}" for index in changed if f"medication_schedule.{index}" not in confirmed]
    if unconfirmed:
        raise JobNotApprovable(
            "A medicine's schedule changed; confirm its structured schedule matches its wording.",
            reason=ApprovalRefusal.MEDICATION_TIMING_UNCONFIRMED,
            details={"paths": unconfirmed},
        )
    return changed


def record_medication_timing_confirmations(
    edited: dict, changed: list[int], *, doctor_id: int, revision: int
) -> None:
    """Consume the flag; record who confirmed which row's structured schedule."""
    metadata = edited.get("plan_metadata")
    if isinstance(metadata, dict):
        metadata.pop(MEDICATION_TIMING_CONFIRMATION_FLAG, None)
    if not changed:
        return
    rows = _rows(edited)
    at = datetime.now(timezone.utc).isoformat()
    record = edited.setdefault("__meta", {}).setdefault("medication_timing_confirmations", [])
    if not isinstance(record, list):
        record = []
        edited["__meta"]["medication_timing_confirmations"] = record
    for index in changed:
        row = rows[index] if isinstance(rows[index], Mapping) else {}
        record.append(
            {
                "path": f"medication_schedule.{index}",
                "revision": revision,
                "doctor_id": doctor_id,
                "at": at,
                "wording": "provenance",
                "structured": {key: row[key] for key in STRUCTURED_KEYS if key in row},
            }
        )
