"""Recording and reading a doctor's statements about Patient 360 fields.

One owner for the rules of §4: a statement names a vocabulary field and a doctor-stated state;
a value state carries a value; ``not_applicable`` says why; every statement is attributed to
its author and appended as the next version of that field. Nothing is updated in place.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.models.patient import Patient
from app.models.patient_clinical_entry import PatientClinicalEntry
from app.models.user import User
from app.schemas import chart_vocabulary as vocab


class EntryRefused(ValueError):
    """The statement breaks a rule of the vocabulary; nothing was recorded."""

    def __init__(self, code: str, message: str, **details):
        super().__init__(message)
        self.code = code
        self.details = details


# A recorded value is bounded: a statement is clinical prose or a small record, not a document.
MAX_VALUE_CHARS = 8000


def validate_statement(*, field: str, state: str, value: Any, reason: str | None, source: str) -> None:
    if not vocab.is_field(field):
        raise EntryRefused("unknown_field", f"{field!r} is not a chart field")
    if state not in vocab.DOCTOR_STATED_STATES:
        raise EntryRefused("unknown_state", f"{state!r} is not a state a clinician may record")
    if source not in vocab.ENTRY_SOURCES:
        raise EntryRefused("unknown_source", f"{source!r} is not an entry source")
    if state in vocab.VALUE_STATES:
        if value is None or value == "" or value == {} or value == []:
            raise EntryRefused("value_required", f"state {state!r} needs a recorded value")
    elif value not in (None, "", {}, []):
        raise EntryRefused("value_not_allowed", f"state {state!r} carries no value")
    if state in vocab.REASON_REQUIRED_STATES and not (reason or "").strip():
        raise EntryRefused("reason_required", f"state {state!r} needs a reason")
    if value is not None:
        import json

        if len(json.dumps(value, ensure_ascii=False)) > MAX_VALUE_CHARS:
            raise EntryRefused("value_too_long", f"a recorded value is at most {MAX_VALUE_CHARS} characters")


def current_entries(db: Session, patient_id: int, clinic_id: int) -> dict[str, PatientClinicalEntry]:
    rows = (
        db.query(PatientClinicalEntry)
        .filter(
            PatientClinicalEntry.patient_id == patient_id,
            PatientClinicalEntry.clinic_id == clinic_id,
            PatientClinicalEntry.is_current.is_(True),
        )
        .all()
    )
    return {row.field: row for row in rows}


def field_history(db: Session, patient_id: int, clinic_id: int, field: str) -> list[PatientClinicalEntry]:
    return (
        db.query(PatientClinicalEntry)
        .filter(
            PatientClinicalEntry.patient_id == patient_id,
            PatientClinicalEntry.clinic_id == clinic_id,
            PatientClinicalEntry.field == field,
        )
        .order_by(PatientClinicalEntry.version.desc())
        .all()
    )


def record_entry(
    db: Session,
    *,
    patient: Patient,
    clinic_id: int,
    field: str,
    state: str,
    value: Any,
    reason: str | None,
    source: str,
    recorded_by: User,
    expected_version: int | None | object = ...,
    has_record: bool = False,
) -> PatientClinicalEntry:
    """Append the next version of ``field`` for ``patient``; the previous version is closed.

    ``expected_version`` (the version the editor opened; None for a first statement) is checked
    under the row lock, so two editors cannot both pass the check (Fable P360 F4); a race on a
    field with no current row is caught by uq_patient_clinical_entry_version and refused the same
    way by the caller. ``has_record``: the field holds a value in its own table (baseline, allergy,
    laboratory result, patient record); a statement may add to it but never say it is absent
    (Fable P360 F2: a recorded severe allergy vanished behind "not assessed").
    """
    if patient.clinic_id != clinic_id:
        raise EntryRefused("wrong_clinic", "the patient is not enrolled in the requested clinic")
    validate_statement(field=field, state=state, value=value, reason=reason, source=source)
    if has_record and state not in vocab.VALUE_STATES:
        raise EntryRefused("recorded_value_exists",
                           f"{field!r} holds a recorded value; a statement can add to it, not declare it absent")
    previous = (
        db.query(PatientClinicalEntry)
        .filter(
            PatientClinicalEntry.patient_id == patient.id,
            PatientClinicalEntry.clinic_id == clinic_id,
            PatientClinicalEntry.field == field,
            PatientClinicalEntry.is_current.is_(True),
        )
        .with_for_update(of=PatientClinicalEntry, nowait=False)
        .one_or_none()
    )
    if expected_version is not ... and expected_version != (previous.version if previous is not None else None):
        raise EntryRefused("stale_version", "the field was saved after it was opened",
                           current_version=previous.version if previous is not None else None)
    if previous is not None:
        previous.is_current = False
    entry = PatientClinicalEntry(
        patient_id=patient.id,
        clinic_id=clinic_id,
        field=field,
        state=state,
        value=value if state in vocab.VALUE_STATES else None,
        reason=(reason or "").strip() or None,
        source=source,
        recorded_by=recorded_by.id,
        version=(previous.version + 1) if previous is not None else 1,
        supersedes_id=previous.id if previous is not None else None,
        is_current=True,
    )
    db.add(entry)
    db.flush()
    return entry


@dataclass(frozen=True)
class Author:
    id: int
    name: str | None


def authors(db: Session, entries: list[PatientClinicalEntry]) -> dict[int, Author]:
    ids = {e.recorded_by for e in entries if e.recorded_by is not None}
    if not ids:
        return {}
    rows = db.query(User).filter(User.id.in_(list(ids))).all()
    return {u.id: Author(u.id, u.full_name) for u in rows}
