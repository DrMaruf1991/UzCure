"""Read-only territorial continuity workspace contract.

The GP and patronage-nurse workspaces need an authorised starting point for
the rural-to-treatment-centre-to-home workflow.  A route shell is not enough:
each row returned here is backed by an active TerritorialAssignment *and* a
current CareOrganizationMember grant, evaluated by ``territorial_grant``.

This module deliberately publishes no clinical-detail, diagnosis, address, or
free-text handover content.  Those fields need purpose-specific endpoints and
their own access/audit contracts.  The summary is sufficient for a team to see
that a handover exists and to select the next protected workflow.
"""

from __future__ import annotations

from collections.abc import Iterable
from types import SimpleNamespace
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.services.notification_reading import patient_names, reader_language, reader_text
from app.api.deps import require_roles
from app.api.deps.territorial_access import territorial_grant
from app.db.database import get_db
from app.domain.plan.lifecycle import PATIENT_VISIBLE_STATUSES
from app.models.patient import Patient
from app.models.notification import Notification
from app.models.plan_exercise import PlanExercise
from app.models.rehab_phase import RehabPhase
from app.models.rehab_plan import RehabPlan
from app.models.territory import CareOrganization, TerritorialAssignment, Territory
from app.models.user import User
from app.services.admin_audit import record_phi_read
from app.services import alert_compat as ac

router = APIRouter()
CommunityWorkspaceUser = Annotated[User, Depends(require_roles(["gp", "nurse"]))]
DatabaseSession = Annotated[Session, Depends(get_db)]


def _queue_for(assignment: TerritorialAssignment) -> str:
    """Map persisted transition state to a navigation queue without guessing."""
    if assignment.handover_state in {
        "treatment_center",
        "preparing_discharge",
        "handover_pending",
        "local_team_assigned",
    }:
        return "handover"
    if assignment.acknowledged_at is None:
        return "acknowledgement"
    if assignment.first_contact_at is None:
        return "first_contact"
    return "follow_up"


def _workspace_items(db: Session, *, user_id: int, role: str) -> list[dict[str, Any]]:
    """Return only assignments the requesting community professional may see.

    Preconditions are evaluated for every candidate rather than trusting the
    GP/nurse id recorded on an assignment: a departed staff member, expired
    cover arrangement, or inactive organisational membership loses visibility
    immediately.  This uses the existing single source of truth for territorial
    access while a set-based policy query is introduced with database RLS.
    """
    assignments: Iterable[TerritorialAssignment] = (
        db.query(TerritorialAssignment)
        .filter(TerritorialAssignment.status == "active")
        .order_by(TerritorialAssignment.created_at.desc())
        .all()
    )
    candidates: list[tuple[TerritorialAssignment, Any]] = []
    for assignment in assignments:
        grant = territorial_grant(db, user_id=user_id, role=role, patient_id=assignment.patient_id)
        if grant is not None and grant.assignment_id == assignment.id:
            candidates.append((assignment, grant))

    if not candidates:
        return []

    patient_ids = [assignment.patient_id for assignment, _ in candidates]
    territory_ids = [assignment.territory_id for assignment, _ in candidates]
    organization_ids = [assignment.organization_id for assignment, _ in candidates]
    patients = {
        patient.id: patient
        for patient in db.query(Patient).filter(Patient.id.in_(patient_ids)).all()
    }
    user_ids = [patient.user_id for patient in patients.values() if patient.user_id]
    users = {
        user.id: user
        for user in (db.query(User).filter(User.id.in_(user_ids)).all() if user_ids else [])
    }
    territories = {
        territory.id: territory
        for territory in db.query(Territory).filter(Territory.id.in_(territory_ids)).all()
    }
    organizations = {
        organization.id: organization
        for organization in db.query(CareOrganization)
        .filter(CareOrganization.id.in_(organization_ids))
        .all()
    }

    items: list[dict[str, Any]] = []
    for assignment, grant in candidates:
        patient = patients.get(assignment.patient_id)
        # An orphaned assignment is a data-integrity problem, not a reason to
        # reveal a synthetic patient identity.  Omit it from the PHI surface.
        if patient is None:
            continue
        person = users.get(patient.user_id) if patient.user_id else None
        territory = territories.get(assignment.territory_id)
        organization = organizations.get(assignment.organization_id)
        items.append(
            {
                "assignment_id": assignment.id,
                "patient_id": patient.id,
                "patient_name": person.full_name if person and person.full_name else None,
                "handover_state": assignment.handover_state,
                "queue": _queue_for(assignment),
                "acknowledged_at": assignment.acknowledged_at,
                "first_contact_at": assignment.first_contact_at,
                "territory": {
                    "id": territory.id,
                    "code": territory.code,
                    "name": territory.name,
                }
                if territory
                else None,
                "organization": {
                    "id": organization.id,
                    "code": organization.code,
                    "name": organization.name,
                }
                if organization
                else None,
                "access_basis": grant.basis,
            }
        )
    return items


def _response(items: list[dict[str, Any]]) -> dict[str, Any]:
    return {"items": items, "summary": {"total": len(items)}}


def _care_plan_response_items(
    assignments: list[dict[str, Any]], plans: Iterable[RehabPlan]
) -> list[dict[str, Any]]:
    """Join authorized assignment identity to governed plan metadata only."""
    assignment_by_patient = {item["patient_id"]: item for item in assignments}
    items: list[dict[str, Any]] = []
    for plan in plans:
        assignment = assignment_by_patient.get(plan.patient_id)
        if assignment is None:
            continue
        items.append(
            {
                "plan_id": plan.id,
                "patient_id": plan.patient_id,
                "patient_name": assignment["patient_name"],
                "status": plan.status,
                "version_number": plan.version_number,
                "current_phase_number": plan.current_phase_number,
                "total_phases": plan.total_phases,
                "approved_at": plan.approved_at,
                "delivered_at": plan.delivered_at,
                "updated_at": plan.updated_at,
                "access_basis": assignment["access_basis"],
            }
        )
    return items


def _care_plan_detail(
    plan: RehabPlan,
    assignment: dict[str, Any],
    phases: Iterable[RehabPhase],
    exercises: Iterable[PlanExercise],
) -> dict[str, Any]:
    """The patient-specific review surface the care-plan queue points to.

    The queue projects governed metadata only (see _care_plan_response_items);
    a GP who has to act on a continuity plan needs the prescription itself:
    diagnosis, phases with their criteria, and each exercise's dose and
    safety lines. Model internals (plan_text, ai_raw_response, hashes) stay
    server-side.
    """
    header = _care_plan_response_items([assignment], [plan])[0]
    by_phase: dict[int, list[dict[str, Any]]] = {}
    ordered = sorted(
        exercises,
        key=lambda e: ((getattr(e, "phase_number", None) or 1), getattr(e, "sort_order", 0) or 0),
    )
    for ex in ordered:
        by_phase.setdefault(getattr(ex, "phase_number", None) or 1, []).append(
            {
                "name": ex.exercise_name,
                "instructions": getattr(ex, "exercise_description", None),
                "target_area": getattr(ex, "target_area", None),
                "sets": ex.sets,
                "reps": ex.reps,
                "hold_seconds": getattr(ex, "hold_seconds", None),
                "duration_minutes": getattr(ex, "duration_minutes", None),
                "frequency": getattr(ex, "frequency", None),
                "days_per_week": getattr(ex, "days_per_week", None),
                "stop_if_pain_exceeds": getattr(ex, "stop_if_pain_exceeds", None),
                "precautions": getattr(ex, "precautions", None),
                "contraindications": getattr(ex, "contraindications", None),
                "video_url": getattr(ex, "video_url", None),
            }
        )

    def _phase(ph: Any, rows: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "phase_number": ph.phase_number,
            "phase_name": getattr(ph, "phase_name", None),
            "clinical_goals": getattr(ph, "clinical_goals", None),
            "entry_criteria": getattr(ph, "entry_criteria", None),
            "exit_criteria": getattr(ph, "exit_criteria", None),
            "regression_criteria": getattr(ph, "regression_criteria", None),
            "expected_duration_days": getattr(ph, "expected_duration_days", None),
            "is_current": bool(getattr(ph, "is_current", False)),
            "exercises": rows,
        }

    phase_items = [
        _phase(ph, by_phase.pop(ph.phase_number, []))
        for ph in sorted(phases, key=lambda p: p.phase_number)
    ]
    # exercises whose phase has no row of its own are still shown, never dropped
    for number in sorted(by_phase):
        phase_items.append(_phase(SimpleNamespace(phase_number=number), by_phase[number]))
    phase_items.sort(key=lambda item: item["phase_number"])
    return {
        **header,
        "diagnosis": getattr(plan, "diagnosis", None),
        "duration_weeks": getattr(plan, "duration_weeks", None),
        "duration_days": getattr(plan, "duration_days", None),
        "phases": phase_items,
    }


def _alert_response_items(
    assignments: list[dict[str, Any]], alerts: Iterable[Notification], lang: str | None = None,
    names: Any = None,
) -> list[dict[str, Any]]:
    """Project unresolved logical alerts for territorially authorised patients."""
    assignment_by_patient = {item["patient_id"]: item for item in assignments}
    seen_groups: set[str] = set()
    items: list[dict[str, Any]] = []
    for alert in alerts:
        patient_id = ac.alert_patient_id(alert)
        assignment = assignment_by_patient.get(patient_id)
        group = ac.alert_group(alert)
        if assignment is None or group in seen_groups:
            continue
        seen_groups.add(group)
        items.append(
            {
                "alert_id": alert.id,
                "patient_id": patient_id,
                "patient_name": assignment["patient_name"],
                "alert_type": alert.notification_type,
                "severity": ac.alert_severity(alert),
                # In the reader's language when the row is templated
                # (app.services.notification_reading owns the rule).
                "message": reader_text(alert, lang, names)[1],
                "acknowledged_at": alert.acknowledged_at,
                "created_at": alert.created_at,
                "access_basis": assignment["access_basis"],
            }
        )
    return items


@router.get("/today")
def get_territory_today(
    current_user: CommunityWorkspaceUser,
    db: DatabaseSession,
):
    """Authorised territorial handover queue for the current GP or nurse."""
    return _response(_workspace_items(db, user_id=current_user.id, role=current_user.role))


@router.get("/patients")
def get_territory_patients(
    current_user: CommunityWorkspaceUser,
    db: DatabaseSession,
):
    """Same protected caseload with a stable patient-oriented endpoint."""
    return _response(_workspace_items(db, user_id=current_user.id, role=current_user.role))


@router.get("/care-plans")
def get_territory_care_plans(
    request: Request,
    current_user: CommunityWorkspaceUser,
    db: DatabaseSession,
):
    """Current clinician-approved plans for the caller's territorial caseload.

    The territorial grant is resolved before the plan query. Draft, validated,
    approved-but-undelivered, rejected, blocked, expired, and superseded plans
    stay hidden. Clinical plan text is intentionally absent from this queue;
    it requires a patient-specific review surface.
    """
    assignments = _workspace_items(db, user_id=current_user.id, role=current_user.role)
    patient_ids = [item["patient_id"] for item in assignments]
    if not patient_ids:
        return _response([])
    visible_statuses = tuple(status.value for status in PATIENT_VISIBLE_STATUSES)
    plans = (
        db.query(RehabPlan)
        .filter(
            RehabPlan.patient_id.in_(patient_ids),
            RehabPlan.is_current_version.is_(True),
            RehabPlan.is_approved.is_(True),
            RehabPlan.status.in_(visible_statuses),
        )
        .order_by(RehabPlan.updated_at.desc(), RehabPlan.id.desc())
        .all()
    )
    items = _care_plan_response_items(assignments, plans)
    for patient_id in {item["patient_id"] for item in items}:
        record_phi_read(
            db,
            actor=current_user,
            patient_id=patient_id,
            resource="territorial_care_plan",
            request=request,
        )
    return _response(items)


@router.get("/care-plans/{plan_id}")
def get_territory_care_plan(
    plan_id: int,
    request: Request,
    current_user: CommunityWorkspaceUser,
    db: DatabaseSession,
):
    """One continuity plan, opened from the care-plan queue (board final round,
    defect 8: "GP plans cannot open"). Authorised through the same territorial
    grant as the queue; a plan outside the caller's caseload is not found."""
    assignments = _workspace_items(db, user_id=current_user.id, role=current_user.role)
    by_patient = {item["patient_id"]: item for item in assignments}
    visible_statuses = tuple(status.value for status in PATIENT_VISIBLE_STATUSES)
    plan = (
        db.query(RehabPlan)
        .filter(
            RehabPlan.id == plan_id,
            RehabPlan.is_approved.is_(True),
            RehabPlan.status.in_(visible_statuses),
        )
        .first()
    )
    if plan is None or plan.patient_id not in by_patient:
        raise HTTPException(status_code=404, detail="Care plan not found")
    phases = (
        db.query(RehabPhase)
        .filter(RehabPhase.plan_id == plan.id)
        .order_by(RehabPhase.phase_number)
        .all()
    )
    exercises = (
        db.query(PlanExercise)
        .filter(PlanExercise.plan_id == plan.id, PlanExercise.is_active.is_(True))
        .order_by(PlanExercise.phase_number, PlanExercise.sort_order)
        .all()
    )
    record_phi_read(
        db,
        actor=current_user,
        patient_id=plan.patient_id,
        resource="territorial_care_plan_detail",
        request=request,
    )
    return _care_plan_detail(plan, by_patient[plan.patient_id], phases, exercises)


@router.get("/alerts")
def get_territory_alerts(
    request: Request,
    current_user: CommunityWorkspaceUser,
    db: DatabaseSession,
):
    """Open clinical alerts for the caller's authorised territorial caseload.

    This queue is read-only. Territorial visibility does not confer the
    specialist alert-disposition authority used by the doctor endpoints.
    Fan-out notification siblings are collapsed to one logical clinical event.
    """
    assignments = _workspace_items(db, user_id=current_user.id, role=current_user.role)
    patient_ids = [item["patient_id"] for item in assignments]
    if not patient_ids:
        return _response([])
    alerts = (
        db.query(Notification)
        .filter(
            Notification.reference_type == ac.ALERT_REFERENCE_TYPE,
            Notification.patient_id.in_(patient_ids),
            Notification.is_resolved.is_(False),
        )
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .all()
    )
    lang = reader_language(db, current_user.id, request.headers.get("accept-language"))
    items = _alert_response_items(assignments, alerts, lang, patient_names(db))
    for patient_id in {item["patient_id"] for item in items}:
        record_phi_read(
            db,
            actor=current_user,
            patient_id=patient_id,
            resource="territorial_alert",
            request=request,
        )
    return _response(items)


@router.get("/queues/{queue}")
def get_territory_queue(
    queue: str,
    current_user: CommunityWorkspaceUser,
    db: DatabaseSession,
):
    """Filter the caller's already-authorised caseload by persisted state."""
    permitted = {"handover", "acknowledgement", "first_contact", "follow_up"}
    if queue not in permitted:
        raise HTTPException(status_code=404, detail="Unknown territorial queue")
    return _response(
        [
            item
            for item in _workspace_items(db, user_id=current_user.id, role=current_user.role)
            if item["queue"] == queue
        ]
    )
