"""The doctor write actions added in v1113, exercised against a real session.

These four are the ones with branches worth a check: an unlock that must be
the mirror of lock and not of advance-phase, an escalation that must not page
twice, a detail read that assembles its trail from four sources, and the audit
tenancy fix. Everything else added in v1113 is a mount, which the contract lock
already covers.
"""

import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from tests.fixture_schema import create_tables, drop_tables

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_doctor_mobile_writes.db")
os.environ.setdefault("ENVIRONMENT", "test")

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.endpoints.audit import get_audit_log_detail, mark_audit_log_reviewed
from app.api.endpoints.doctor_notifications import (
    escalate_doctor_notification,
    get_doctor_notification_detail,
)
from app.api.endpoints.patient_dashboard import (
    doctor_lock_progression,
    doctor_unlock_progression,
)
from app.models.ai_audit_log import AIAuditLog
from app.models.clinic import Clinic
from app.models.doctor_action import DoctorAction
from app.models.doctor_patient import DoctorPatient
from app.models.doctor_patient_assignment_event import DoctorPatientAssignmentEvent
from app.models.notification import Notification
from app.models.patient import Patient
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.plan_visibility import PlanVisibilityRule
from app.models.rehab_plan import RehabPlan
from app.models.user import User

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(
    autocommit=False, autoflush=False, bind=engine, expire_on_commit=False
)

TABLES = [
    Clinic.__table__,
    User.__table__,
    Patient.__table__,
    RehabPlan.__table__,
    PlanVisibilityRule.__table__,
    DoctorPatient.__table__,
    DoctorPatientAssignmentEvent.__table__,
    PatientEnrollmentEvent.__table__,
    DoctorAction.__table__,
    Notification.__table__,
    AIAuditLog.__table__,
]


@pytest.fixture
def ctx():
    drop_tables(engine, TABLES)
    create_tables(engine, TABLES)
    db = TestingSessionLocal()

    clinic = Clinic(name="C", slug="c", address="a", is_active=True)
    db.add(clinic)
    db.flush()

    doctor = User(role="doctor", is_active=True, phone="+998900000001", full_name="Dr Own")
    other = User(role="doctor", is_active=True, phone="+998900000002", full_name="Dr Other")
    pat_user = User(role="patient", is_active=True, phone="+998900000003", full_name="P")
    db.add_all([doctor, other, pat_user])
    db.flush()

    patient = Patient(clinic_id=clinic.id, user_id=pat_user.id, enrollment_status="active")
    db.add(patient)
    db.flush()
    # Current treatment authority is required; historical plan authorship alone
    # does not authorize lock/unlock after transfer or discharge.
    db.add(DoctorPatient(doctor_id=doctor.id, patient_id=patient.id,
                         clinic_id=clinic.id, status="active"))

    plan = RehabPlan(
        patient_id=patient.id,
        doctor_id=doctor.id,
        clinic_id=clinic.id,
        diagnosis="Ischemic stroke",
        plan_text="{}",
    )
    db.add(plan)
    db.flush()
    db.add(PlanVisibilityRule(plan_id=plan.id, patient_id=patient.id, clinic_id=clinic.id))
    db.commit()

    try:
        yield SimpleNamespace(
            db=db, clinic=clinic, doctor=doctor, other=other, patient=patient, plan=plan
        )
    finally:
        db.close()


def _as_user(user):
    return SimpleNamespace(id=user.id, role=user.role, full_name=user.full_name)


# ── unlock is the mirror of lock ────────────────────────────────────────


def test_unlock_clears_the_lock_that_lock_set(ctx):
    doctor = _as_user(ctx.doctor)

    doctor_lock_progression(
        plan_id=ctx.plan.id,
        reason="BP unstable",
        token_data=doctor,
        db=ctx.db,
        clinic_id=ctx.clinic.id,
    )
    rule = (
        ctx.db.query(PlanVisibilityRule).filter(PlanVisibilityRule.plan_id == ctx.plan.id).first()
    )
    assert rule.is_locked is True
    assert rule.lock_reason == "BP unstable"

    doctor_unlock_progression(
        plan_id=ctx.plan.id,
        reason="reviewed, cleared",
        token_data=doctor,
        db=ctx.db,
        clinic_id=ctx.clinic.id,
    )
    ctx.db.refresh(rule)
    # The WHOLE tuple, not just the flag: a stale `lock_reason` beside
    # `is_locked=False` would describe a pause that is not in force.
    assert rule.is_locked is False
    assert rule.lock_reason is None
    assert rule.locked_at is None
    assert rule.locked_by is None


def test_unlock_refuses_another_doctors_plan(ctx):
    with pytest.raises(HTTPException) as exc:
        doctor_unlock_progression(
            plan_id=ctx.plan.id,
            reason="not mine",
            token_data=_as_user(ctx.other),
            db=ctx.db,
            clinic_id=ctx.clinic.id,
        )
    assert exc.value.status_code == 404


# ── escalation pages once ───────────────────────────────────────────────


def _alert(ctx, **kw):
    row = Notification(
        user_id=kw.pop("user_id", ctx.doctor.id),
        patient_id=ctx.patient.id,
        title="Deterioration risk",
        body="BP 178/104",
        notification_type="patient_alert",
        priority="critical",
        **kw,
    )
    ctx.db.add(row)
    ctx.db.commit()
    return row


@pytest.mark.asyncio
async def test_escalating_twice_pages_one_clinician(ctx, monkeypatch):
    alert = _alert(ctx)
    calls = []

    async def fake_notify(db, event_type, **kwargs):
        calls.append(kwargs["doctor_user_id"])
        return {}

    monkeypatch.setattr("app.services.notification_router.notify_async", fake_notify, raising=True)
    monkeypatch.setattr(
        "app.services.escalation_policy.next_recipient",
        lambda db, *, patient_id, current_user_id: ctx.other.id,
        raising=True,
    )

    first = await escalate_doctor_notification(
        notification_id=alert.id,
        reason="needs cardiology",
        current_user=_as_user(ctx.doctor),
        db=ctx.db,
    )
    second = await escalate_doctor_notification(
        notification_id=alert.id,
        reason="needs cardiology",
        current_user=_as_user(ctx.doctor),
        db=ctx.db,
    )

    assert calls == [ctx.other.id], "a second tap paged a second clinician"
    assert first["escalation_level"] == 1
    assert second["escalation_level"] == 1
    assert second["already_escalated"] is True

    ctx.db.refresh(alert)
    # Escalating IS acknowledging — otherwise the timeout sweeper stays armed
    # on a row a human has already acted on.
    assert alert.acknowledged_at is not None
    assert alert.escalated_to_user_id == ctx.other.id


@pytest.mark.asyncio
async def test_escalation_with_nobody_to_escalate_to_is_a_409(ctx, monkeypatch):
    alert = _alert(ctx)
    monkeypatch.setattr(
        "app.services.escalation_policy.next_recipient",
        lambda db, *, patient_id, current_user_id: None,
        raising=True,
    )
    with pytest.raises(HTTPException) as exc:
        await escalate_doctor_notification(
            notification_id=alert.id,
            reason=None,
            current_user=_as_user(ctx.doctor),
            db=ctx.db,
        )
    assert exc.value.status_code == 409


# ── the detail read assembles a real trail ──────────────────────────────


def test_detail_returns_the_trail_in_order(ctx):
    now = datetime.now(timezone.utc)
    alert = _alert(ctx, sent_at=now - timedelta(hours=3))
    alert.acknowledged_at = now - timedelta(hours=2)
    alert.acknowledged_by = ctx.doctor.id
    ctx.db.add(
        Notification(
            user_id=ctx.other.id,
            patient_id=ctx.patient.id,
            title="Escalated",
            body="unacknowledged",
            notification_type="escalation_unacknowledged",
            priority="critical",
            reference_type="notification",
            reference_id=alert.id,
            created_at=now - timedelta(hours=1),
        )
    )
    ctx.db.add(
        DoctorAction(
            patient_id=ctx.patient.id,
            plan_id=ctx.plan.id,
            clinic_id=ctx.clinic.id,
            doctor_id=ctx.doctor.id,
            action_type="pause",
            rationale="paused pending review",
            created_at=now - timedelta(minutes=30),
        )
    )
    rule = (
        ctx.db.query(PlanVisibilityRule).filter(PlanVisibilityRule.plan_id == ctx.plan.id).first()
    )
    rule.is_locked = True
    ctx.db.commit()

    detail = get_doctor_notification_detail(
        notification_id=alert.id, current_user=_as_user(ctx.doctor), db=ctx.db
    )

    actions = [e.action for e in detail.trail]
    assert actions == ["alert_raised", "acknowledged", "clinician_notified", "pause"]
    assert [e.at for e in detail.trail] == sorted(e.at for e in detail.trail)
    # Current state, not only history: "is the patient still moving?"
    assert detail.progression_locked is True
    assert detail.patient_id == ctx.patient.id


def test_detail_hides_another_doctors_alert(ctx):
    alert = _alert(ctx)
    with pytest.raises(HTTPException) as exc:
        get_doctor_notification_detail(
            notification_id=alert.id, current_user=_as_user(ctx.other), db=ctx.db
        )
    assert exc.value.status_code == 404


# ── the audit tenancy fix ───────────────────────────────────────────────


def _audit_row(ctx, doctor_id):
    row = AIAuditLog(
        audit_id=f"aud-{doctor_id}",
        action_type="plan_generation",
        patient_id=ctx.patient.id,
        doctor_id=doctor_id,
        status="success",
        requires_review="false",
    )
    ctx.db.add(row)
    ctx.db.commit()
    return row


def test_a_doctor_cannot_read_another_doctors_audit_row(ctx):
    """Before v1113 this returned the row: the lookup was by audit_id alone."""
    _audit_row(ctx, ctx.doctor.id)
    with pytest.raises(HTTPException) as exc:
        get_audit_log_detail(
            audit_id=f"aud-{ctx.doctor.id}", db=ctx.db, current_user=_as_user(ctx.other)
        )
    assert exc.value.status_code == 404

    own = get_audit_log_detail(
        audit_id=f"aud-{ctx.doctor.id}", db=ctx.db, current_user=_as_user(ctx.doctor)
    )
    assert own.audit_id == f"aud-{ctx.doctor.id}"


def test_a_doctor_cannot_stamp_review_on_another_doctors_audit_row(ctx):
    _audit_row(ctx, ctx.doctor.id)
    with pytest.raises(HTTPException) as exc:
        mark_audit_log_reviewed(
            audit_id=f"aud-{ctx.doctor.id}", db=ctx.db, current_user=_as_user(ctx.other)
        )
    assert exc.value.status_code == 404
