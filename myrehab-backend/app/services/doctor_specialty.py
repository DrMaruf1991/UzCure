"""Canonical, profile-owned doctor specialty classification."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.doctor import Doctor, DoctorSpecialtyAudit
from app.models.eb_notification import DoctorEBPreferences
from app.services.specialty_domains import (
    SPECIALTY_DOMAINS,
    parent_specialty,
    subspecialty_belongs_to,
)

logger = logging.getLogger(__name__)

_ALIASES = {
    "physical_medicine": "rehabilitation",
    "physical_medicine_and_rehabilitation": "rehabilitation",
    "pmr": "rehabilitation",
    "general_practice": "family_medicine",
    "gp": "family_medicine",
    "obgyn": "obstetrics_gynecology",
}


def _clean(value: str | None) -> str:
    return "_".join((value or "").strip().lower().replace("-", " ").split())


_NO_SPECIALTY = frozenset({"general", "unspecified", "unknown"})


def public_specialty(value: str | None) -> str | None:
    """A doctor's specialty as clients may see it: the stored value, or None when none is recorded.

    `Doctor.specialty` defaults to the placeholder "unspecified", and the placeholders
    canonicalize_specialty() rejects ("general", "unspecified", "unknown", blank)
    all mean no specialty was declared. A serializer must never hand those words to a
    client as if they named a specialty: the patient's care-team screen printed
    "unspecified" under the doctor's name in every language. A real but unrecognised
    value is still returned, because it is information.
    """
    clean = _clean(value)
    if not clean or clean in _NO_SPECIALTY:
        return None
    return value.strip() if value else None


# What the specialty selection step itself needs while a doctor is held: signing in and out,
# the session probe, language, the specialty list and the declaration. Nothing else — and
# for the two specialty routes, only the methods the selection step uses (external review:
# the predicate compared bare paths, so every method was exempt, and "/profession/" was
# held while "/profession" was not).
_SPECIALTY_GATE_OPEN_PREFIXES = ("/api/auth/",)
_SPECIALTY_GATE_OPEN_ROUTES: dict[str, frozenset[str]] = {
    "/api/eb-feed/specialties": frozenset({"GET", "HEAD"}),
    "/api/eb-feed/profession": frozenset({"GET", "HEAD", "PUT"}),
}


def specialty_required(*, role: str | None, specialty: str | None) -> bool:
    """True for a doctor who has not chosen a specialty yet (none, or a placeholder)."""
    return (role or "").lower() == "doctor" and public_specialty(specialty) is None


def specialty_gate_applies(*, path: str, method: str, workspace_read_only: bool) -> bool:
    """Whether a held doctor's `method` request to `path` is stopped until a specialty is chosen.

    A read-only workspace session is never held: it cannot save a declaration
    (WorkspaceReadOnlyMiddleware rejects the PUT), so holding it would trap it.
    One trailing slash is not a different route.
    """
    if workspace_read_only:
        return False
    route = path.rstrip("/") or "/"
    if (method or "").upper() in _SPECIALTY_GATE_OPEN_ROUTES.get(route, frozenset()):
        return False
    return not path.startswith(_SPECIALTY_GATE_OPEN_PREFIXES)


def lock_doctor_row(db: Session, doctor: Doctor) -> Doctor:
    """Take the doctor's row lock and re-read it; every specialty writer starts here.

    Declaration, automatic confirmation, assignment, proposal and review all read the
    doctor, decide, and write. Without a shared lock two of them decide on the same stale
    row (external review F2, reproduced on Postgres): two first declarations were both
    accepted as initial, and two reconciliations both wrote a confirmation. SELECT ... FOR
    UPDATE makes the second writer wait for the first to commit and then decide on the
    committed row.

    The session is flushed first: SessionLocal has autoflush=False, and re-reading without
    flushing would discard the caller's own unsaved edits (verify_doctor sets is_verified
    and then confirms). Returns the same instance, refreshed.
    """
    db.flush()
    db.execute(select(Doctor.id).where(Doctor.id == doctor.id).with_for_update())
    db.refresh(doctor)
    return doctor


def canonicalize_specialty(value: str | None) -> str:
    clean = _clean(value)
    if not clean or clean in _NO_SPECIALTY:
        raise ValueError("unsupported_specialty")
    clean = _ALIASES.get(clean, clean)
    parent = parent_specialty(clean)
    if not parent or parent not in SPECIALTY_DOMAINS:
        raise ValueError("unsupported_specialty")
    return parent


def validate_subspecialties(specialty: str, values: list[str] | None) -> list[str]:
    canonical = canonicalize_specialty(specialty)
    result: list[str] = []
    seen: set[str] = set()
    for raw in values or []:
        if not isinstance(raw, str):
            raise ValueError("unsupported_subspecialty")
        clean = " ".join(raw.strip().split())
        key = _clean(clean)
        if not key:
            continue
        # `subspecialty_belongs_to`, not `parent_specialty(key) == canonical`:
        # the 2026-09-17 split re-parented stored pairs such as neurology +
        # "neurosurgery", which must keep validating on the doctor's next save.
        if len(clean) > 100 or not subspecialty_belongs_to(key, canonical):
            raise ValueError("unsupported_subspecialty")
        if key not in seen:
            seen.add(key)
            result.append(clean)
    return result


def _audit(
    doctor: Doctor,
    actor_user_id: int,
    specialty: str,
    subs: list[str],
    reason: str,
    resulting_status: str = "verified",
):
    return DoctorSpecialtyAudit(
        doctor_id=doctor.id,
        changed_by_user_id=actor_user_id,
        previous_specialty=doctor.specialty,
        previous_subspecialties=list(doctor.subspecialties or []),
        requested_specialty=specialty,
        requested_subspecialties=subs,
        previous_status=doctor.specialty_status,
        resulting_status=resulting_status,
        reason=reason,
    )


def assign_specialty(
    db: Session,
    doctor: Doctor,
    specialty: str,
    subspecialties: list[str] | None,
    *,
    actor_user_id: int,
    reason: str,
) -> None:
    """Set a doctor's classification on an administrator's authority.

    An administrator's assignment is itself the review, so it lands confirmed.
    Raises ValueError ("unsupported_specialty" / "unsupported_subspecialty")
    for anything outside the canonical vocabulary.
    """
    canonical = canonicalize_specialty(specialty)
    subs = validate_subspecialties(canonical, subspecialties)
    lock_doctor_row(db, doctor)
    # An administrator setting the specialty decides any open request too.
    _close_open_request(db, doctor, "superseded", actor_user_id)
    db.add(_audit(doctor, actor_user_id, canonical, subs, reason))
    doctor.specialty = canonical
    doctor.subspecialties = subs
    doctor.specialty_status = "verified"
    doctor.specialty_version = (doctor.specialty_version or 0) + 1
    doctor.specialty_confirmed_at = datetime.now(timezone.utc)

    prefs = db.query(DoctorEBPreferences).filter(DoctorEBPreferences.doctor_id == doctor.id).first()
    if not prefs:
        prefs = DoctorEBPreferences(doctor_id=doctor.id)
        db.add(prefs)
    # Mirror kept because the EB news worker and notification jobs read it.
    prefs.specialty = canonical
    prefs.subspecialties = subs


def propose_specialty(
    db: Session,
    doctor: Doctor,
    specialty: str,
    subspecialties: list[str] | None,
    *,
    actor_user_id: int,
    reason: str,
) -> None:
    """Record a specialty someone other than the system admin supplied, as pending (ADD-SPEC-010).

    A clinic admin creating a doctor may say what the doctor practises, but only the
    system-admin policy confirms it: it becomes verified by reconcile_specialty_confirmation()
    once the doctor is approved, the membership is active and the clinic is integrated.
    """
    canonical = canonicalize_specialty(specialty)
    subs = validate_subspecialties(canonical, subspecialties)
    lock_doctor_row(db, doctor)
    db.add(_audit(doctor, actor_user_id, canonical, subs, reason, resulting_status="pending"))
    doctor.specialty = canonical
    doctor.subspecialties = subs
    doctor.specialty_status = "pending"
    doctor.specialty_version = (doctor.specialty_version or 0) + 1
    prefs = db.query(DoctorEBPreferences).filter(DoctorEBPreferences.doctor_id == doctor.id).first()
    if not prefs:
        prefs = DoctorEBPreferences(doctor_id=doctor.id)
        db.add(prefs)
    prefs.specialty = canonical
    prefs.subspecialties = subs
    reconcile_specialty_confirmation(db, doctor)


class NoPendingSpecialtyChange(LookupError):
    pass


# A change request's own state (DoctorSpecialtyAudit.request_state, v1135). Only the system
# admin resolves a request — by review, or by assigning a specialty — and a newer request
# from the doctor supersedes it. No other audit row (automatic confirmation, a declaration,
# a clinic-admin proposal) touches it: before v1135 the open request was "the newest audit
# row, if pending_review", and any of those rows silently closed it (external review F1).
REQUEST_OPEN = "open"


def _open_request_query(db: Session):
    return db.query(DoctorSpecialtyAudit).filter(DoctorSpecialtyAudit.request_state == REQUEST_OPEN)


def pending_specialty_change(db: Session, doctor: Doctor) -> DoctorSpecialtyAudit | None:
    """The doctor's open change request, or None."""
    return (
        _open_request_query(db)
        .filter(DoctorSpecialtyAudit.doctor_id == doctor.id)
        .order_by(DoctorSpecialtyAudit.created_at.desc(), DoctorSpecialtyAudit.id.desc())
        .first()
    )


def pending_specialty_changes(
    db: Session, doctor_ids: list[int]
) -> dict[int, DoctorSpecialtyAudit]:
    """The open change request per doctor, for a page of doctors, reading only open requests."""
    if not doctor_ids:
        return {}
    return {
        row.doctor_id: row
        for row in _open_request_query(db)
        .filter(DoctorSpecialtyAudit.doctor_id.in_(doctor_ids))
        .all()
    }


def pending_change_payload(row: DoctorSpecialtyAudit | None) -> dict | None:
    if row is None:
        return None
    return {
        "specialty": row.requested_specialty,
        "subspecialties": list(row.requested_subspecialties or []),
        "requested_at": row.created_at,
    }


def doctors_with_pending_specialty_change(db: Session, doctor_ids: list[int]) -> set[int]:
    """`pending_specialty_change` for a page of doctors (`Doctor.id`s), in one query."""
    if not doctor_ids:
        return set()
    return {
        doctor_id
        for (doctor_id,) in db.query(DoctorSpecialtyAudit.doctor_id)
        .filter(
            DoctorSpecialtyAudit.request_state == REQUEST_OPEN,
            DoctorSpecialtyAudit.doctor_id.in_(doctor_ids),
        )
        .all()
    }


def _close_open_request(db: Session, doctor: Doctor, state: str, actor_user_id: int) -> None:
    for row in _open_request_query(db).filter(DoctorSpecialtyAudit.doctor_id == doctor.id).all():
        row.request_state = state
        row.resolved_at = datetime.now(timezone.utc)
        row.resolved_by_user_id = actor_user_id
    db.flush()


def request_specialty_change(
    db: Session, doctor: Doctor, specialty: str, subspecialties: list[str], *, actor_user_id: int
) -> DoctorSpecialtyAudit:
    """A verified doctor asks to change a specialty they hold; the system admin decides.

    A newer request replaces the doctor's older open one: the admin reviews what the doctor
    asks for now, and the database allows one open request per doctor.
    """
    _close_open_request(db, doctor, "superseded", actor_user_id)
    row = _audit(
        doctor,
        actor_user_id,
        specialty,
        subspecialties,
        "specialty_change_requires_review",
        resulting_status="pending_review",
    )
    row.previous_status = doctor.specialty_status
    row.request_state = REQUEST_OPEN
    db.add(row)
    return row


def resolve_specialty_change(
    db: Session, doctor: Doctor, *, approve: bool, actor_user_id: int
) -> None:
    lock_doctor_row(db, doctor)
    pending = pending_specialty_change(db, doctor)
    if pending is None:
        raise NoPendingSpecialtyChange()
    requested = (pending.requested_specialty, list(pending.requested_subspecialties or []))
    _close_open_request(db, doctor, "approved" if approve else "rejected", actor_user_id)
    if approve:
        assign_specialty(
            db,
            doctor,
            requested[0],
            requested[1],
            actor_user_id=actor_user_id,
            reason="specialty_change_approved",
        )
    else:
        subs = list(doctor.subspecialties or [])
        db.add(_audit(doctor, actor_user_id, doctor.specialty, subs, "specialty_change_rejected"))


def specialty_confirmation_ready(db: Session, doctor: Doctor) -> bool:
    """Whether a doctor's chosen specialty is confirmed under system-admin authority (ADD-SPEC-010).

    The system admin, not a clinic admin, is the confirming authority. Confirmation is
    automatic once all three hold: the system admin verified the doctor, a clinic approved
    the doctor's membership, and that clinic is integrated (active) in UzCure.
    """
    from app.models.clinic import Clinic
    from app.models.doctor_clinic_membership import DoctorClinicMembership

    if not doctor.is_verified:
        return False
    return (
        db.query(DoctorClinicMembership.id)
        .join(Clinic, Clinic.id == DoctorClinicMembership.clinic_id)
        .filter(
            DoctorClinicMembership.doctor_user_id == doctor.user_id,
            DoctorClinicMembership.status == "active",
            Clinic.is_active.is_(True),
        )
        .first()
        is not None
    )


def reconcile_specialty_confirmation(db: Session, doctor: Doctor) -> bool:
    """Confirm a pending chosen specialty the moment its conditions hold; True when it did.

    Called at declaration, at system-admin verification and on every request of a doctor
    whose specialty is pending, so it does not matter which path turned the last condition
    true (verification, any of the membership approval paths, clinic activation): the next
    request confirms it. The audit names the system admin who verified the doctor.
    """
    if doctor.specialty_status != "pending" or public_specialty(doctor.specialty) is None:
        return False
    # Decide on the locked, committed row: another request may have confirmed or changed it.
    lock_doctor_row(db, doctor)
    if doctor.specialty_status != "pending" or public_specialty(doctor.specialty) is None:
        return False
    if not specialty_confirmation_ready(db, doctor):
        return False
    subs = list(doctor.subspecialties or [])
    # Nobody clicked: the system confirms the doctor's own choice by the system-admin policy,
    # so the audit records the doctor as the one whose choice it was.
    db.add(
        _audit(
            doctor, doctor.user_id, doctor.specialty, subs, "auto_confirmed_by_system_admin_policy"
        )
    )
    doctor.specialty_status = "verified"
    doctor.specialty_confirmed_at = datetime.now(timezone.utc)
    return True


def confirm_pending_specialty_in_own_transaction(doctor_id: int) -> bool:
    """Automatic confirmation for a request, in a short transaction of its own; True when it did.

    External review F3, reproduced on Postgres: reconciliation ran inside get_current_user and
    called commit() on the REQUEST's session, so it committed whatever that session held (work
    the request would otherwise have rolled back), and a failing confirmation write escaped
    the dependency, answering 500/409 to every request of that doctor, including
    /auth/session-context and /auth/logout, on every retry.

    Here the confirmation commits only itself. A failure rolls back, is logged without PHI,
    and leaves the choice pending: the doctor keeps the unconfirmed state (no confirmed-
    specialty access is granted) and the next request retries.
    """
    from app.db.database import SessionLocal

    session = SessionLocal()
    try:
        doctor = session.query(Doctor).filter(Doctor.id == doctor_id).first()
        if doctor is None or not reconcile_specialty_confirmation(session, doctor):
            session.rollback()
            return False
        session.commit()
        return True
    except Exception as exc:  # noqa: BLE001 - confirmation must never block the request
        session.rollback()
        logger.warning(
            "[specialty] automatic confirmation failed for doctor_id=%s (%s); stays pending",
            doctor_id,
            type(exc).__name__,
        )
        return False
    finally:
        session.close()


def confirm_declared_specialty(db: Session, doctor: Doctor, *, actor_user_id: int) -> None:
    """Verifying a doctor confirms the specialty they chose, once their clinic is ready too."""
    reconcile_specialty_confirmation(db, doctor)
