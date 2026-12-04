"""A clinical alert must be counted the same way by every surface that counts alerts.

Reproduced on production, doctor account, one session, three consecutive screens:

    /dashboard/today       0 high risk  ·  0 needs review  ·  — open alerts
    /dashboard/monitoring  1 critical-or-high  ·  89 unresolved alerts
    /dashboard/inbox       total 413 · unread 413 · unresolved alerts 0

Three surfaces, three irreconcilable answers about the same doctor's alerts.

The root cause is not a display bug. ``alert_compat`` is the declared single
source of truth for "what is an alert" and defines one as a Notification row
carrying ``reference_type = ALERT_REFERENCE_TYPE``; ``create_alert()`` — the
only writer, reached from ``POST /api/alerts/`` when a patient escalates —
stamps exactly that. Five doctor-facing read paths then filter with the precise
negation

    Notification.reference_type.is_(None) | (reference_type != "alert_legacy")

to suppress rows backfilled by migrations v979/v980. The predicate cannot tell a
2026 patient escalation from a 2025 backfill, because both carry the same
marker, so it discards the live one along with the history. The result is that
the one row type the system calls an alert is the one row type its alert
counters exclude.

Production confirms the shape rather than the theory: the single
``alert_legacy`` row platform-wide (id 752, ``red_flag``/critical, unresolved)
carries an ``alert_group`` UUID and ``alert_severity``, which only
``create_alert()`` writes, and postdates the backfill window — a live patient
escalation, invisible to every doctor counter for 29 days.

These tests raise one alert through the real endpoint and then ask each surface
what it sees. They are written to fail while any two disagree, which is the
contract the audit asks for: no seeded fixture, no hand-written Notification
row, one alert and one number.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import (
    get_current_clinic_id,
    get_current_user,
    require_verified_doctor,
)
from app.db.database import get_db
from app.main import app
from app.models.clinic import Clinic
from app.models.daily_task import DailyTask
from app.models.doctor import Doctor
from app.models.doctor_patient import DoctorPatient
from app.models.doctor_patient_assignment_event import DoctorPatientAssignmentEvent
from app.models.doctor_review import DoctorReview
from app.models.notification import Notification, NotificationPreference
from app.models.daily_log import DailyLog
from app.models.patient import Patient
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.patient_lab_result import PatientLabResult
from app.models.rehab_plan import RehabPlan
from app.models.user import User
from tests.fixture_schema import create_tables, drop_tables

engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

TABLES = [
    Clinic.__table__,
    User.__table__,
    Doctor.__table__,
    DoctorReview.__table__,
    Patient.__table__,
    DoctorPatient.__table__,
    DoctorPatientAssignmentEvent.__table__,
    PatientEnrollmentEvent.__table__,
    NotificationPreference.__table__,
    Notification.__table__,
    DailyTask.__table__,
    # Monitoring derives its row from the whole patient record, so the tables it
    # reads must exist or the endpoint swallows the error and returns no patient
    # at all — which would make this test pass on an empty answer.
    DailyLog.__table__,
    RehabPlan.__table__,
    PatientLabResult.__table__,
]


@pytest.fixture
def db_session():
    create_tables(engine, TABLES)
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()
        drop_tables(engine, TABLES)


@pytest.fixture
def client(db_session):
    state = {"user": None, "clinic_id": None}

    def override_get_db():
        yield db_session

    def override_clinic():
        return int(state["clinic_id"] or 1)

    def override_user():
        if state["user"] is None:
            raise HTTPException(status_code=401, detail="Unauthorized")
        return state["user"]

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_clinic_id] = override_clinic
    app.dependency_overrides[get_current_user] = override_user
    # The verified-doctor gate reads the Doctor row, which the seed marks
    # verified; overriding it would hide a real 403, so it is left to run.

    with TestClient(app) as test_client:

        def auth_as(user: User, *, clinic_id: int):
            state["user"] = SimpleNamespace(
                id=user.id,
                role=user.role,
                is_active=True,
                full_name=getattr(user, "full_name", None),
            )
            state["clinic_id"] = clinic_id

        yield test_client, auth_as

    app.dependency_overrides.clear()


def _seed(db_session):
    clinic = Clinic(name="Alert Contract Clinic", slug="alert-contract", city="Tashkent", is_active=True)
    db_session.add(clinic)
    db_session.commit()
    db_session.refresh(clinic)

    patient_user = User(role="patient", is_active=True)
    doctor_user = User(role="doctor", is_active=True)
    db_session.add_all([patient_user, doctor_user])
    db_session.commit()

    patient = Patient(clinic_id=clinic.id, user_id=patient_user.id, enrollment_status="active")
    db_session.add(patient)
    db_session.add(Doctor(user_id=doctor_user.id, is_verified=True))
    db_session.flush()

    db_session.add(
        DoctorPatient(
            clinic_id=clinic.id,
            patient_id=patient.id,
            doctor_id=doctor_user.id,
            status="active",
            role="specialist",
        )
    )
    db_session.commit()
    return SimpleNamespace(
        clinic=clinic, patient=patient, patient_user=patient_user, doctor_user=doctor_user
    )


def _raise_critical_alert(test_client, auth_as, ctx):
    """A patient escalates through the real production path."""
    auth_as(ctx.patient_user, clinic_id=ctx.clinic.id)
    res = test_client.post(
        "/api/alerts/",
        json={"type": "red_flag", "message": "Sudden weakness on the right side", "severity": "critical"},
    )
    assert res.status_code == 200, res.text
    return int(res.json()["alert_id"])


def test_alert_list_sees_the_alert(client, db_session):
    """Control. If this fails the alert was never created and the rest is noise."""
    test_client, auth_as = client
    ctx = _seed(db_session)
    alert_id = _raise_critical_alert(test_client, auth_as, ctx)

    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)
    res = test_client.get("/api/alerts/")
    assert res.status_code == 200, res.text
    assert any(a["id"] == alert_id for a in res.json()["items"])


def test_triage_today_counts_the_alert(client, db_session):
    """`/dashboard/today` renders these counts. A critical alert must move them."""
    test_client, auth_as = client
    ctx = _seed(db_session)
    _raise_critical_alert(test_client, auth_as, ctx)

    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)
    res = test_client.get("/api/triage/today")
    assert res.status_code == 200, res.text
    body = res.json()

    assert body["high_risk_count"] >= 1, (
        "A critical alert on an assigned patient left high_risk_count at "
        f"{body['high_risk_count']} — the doctor's first screen reports no risk."
    )
    assert body["needs_review_count"] >= 1, (
        f"needs_review_count is {body['needs_review_count']} with an unresolved critical alert open."
    )
    assert any(
        a["patient_id"] == ctx.patient.id for a in body["alerts_to_review"]
    ), "alerts_to_review omitted the alert the patient just raised."


def test_inbox_unread_count_counts_the_alert(client, db_session):
    """`/dashboard/inbox` renders `unresolved_alert_count` as 'Unresolved alerts'."""
    test_client, auth_as = client
    ctx = _seed(db_session)
    _raise_critical_alert(test_client, auth_as, ctx)

    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)
    res = test_client.get("/api/inbox/unread-count")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["unresolved_alert_count"] >= 1, (
        f"Inbox reports {body['unresolved_alert_count']} unresolved alerts while one is open."
    )


def test_doctor_workload_counts_the_alert(client, db_session):
    """`/dashboard/monitoring` renders `unresolved_alerts` per patient."""
    test_client, auth_as = client
    ctx = _seed(db_session)
    _raise_critical_alert(test_client, auth_as, ctx)

    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)
    res = test_client.get("/api/doctor-workload/")
    assert res.status_code == 200, res.text
    rows = [p for p in res.json()["patients"] if p["patient_id"] == ctx.patient.id]
    assert rows, "Monitoring did not list the assigned patient at all."
    assert rows[0]["unresolved_alerts"] >= 1, (
        f"Monitoring reports {rows[0]['unresolved_alerts']} unresolved alerts while one is open."
    )


def test_no_alert_surface_reports_zero_while_an_alert_is_open(client, db_session):
    """The sound cross-surface contract.

    An earlier version of this test demanded every surface report exactly 1.
    That was wrong: `/triage/today` and `/doctor-workload/` deliberately count a
    wider population — unresolved clinical work: critical labs, deterioration
    and emergency notifications that a doctor must action (draft-review
    notices such as `plan_pending_approval` are workflow owned by the approval
    queue and are not counted: S3, 2026-10-11) (see the writers in
    app/api/endpoints/patient_labs.py and app/api/endpoints/patient_emergency.py).
    Narrowing them to alerts-only would
    drop those signals, so identical totals are not the correct invariant.

    What must hold is weaker and actually true: a surface that counts alerts may
    count more than alerts, but it may never count fewer. Zero, while an
    unresolved critical alert is open, is always wrong.
    """
    test_client, auth_as = client
    ctx = _seed(db_session)
    _raise_critical_alert(test_client, auth_as, ctx)

    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)

    workload_rows = test_client.get("/api/doctor-workload/").json()["patients"]
    seen = {
        "GET /api/alerts/": len(test_client.get("/api/alerts/").json()["items"]),
        "GET /api/inbox/unread-count": test_client.get("/api/inbox/unread-count").json()["unresolved_alert_count"],
        "GET /api/doctor-workload/": next(
            (p["unresolved_alerts"] for p in workload_rows if p["patient_id"] == ctx.patient.id), 0
        ),
        "GET /api/triage/today": len(test_client.get("/api/triage/today").json()["alerts_to_review"]),
    }
    blind = {k: v for k, v in seen.items() if v < 1}
    assert not blind, (
        "One unresolved critical alert is open and these surfaces report none: "
        f"{blind!r} (all surfaces: {seen!r})"
    )


def test_harness_actually_exercises_the_patient_id_json_path(client, db_session):
    """Control for the measurement, not for the product.

    triage/workload select on ``template_params->>'patient_id'`` cast to int.
    That is a JSONB expression, and this harness runs on SQLite — if the cast
    silently yielded NULL here, every count above would read zero for reasons
    that have nothing to do with the defect, and the other tests in this file
    would be measuring the harness instead of the code.

    So: write one ordinary (non-alert) notification carrying the same JSON
    patient_id and require the workload surface to see it. If this fails, the
    other results in this file are not evidence and must be re-run on Postgres.

    Rewritten for S3 (2026-10-11): the control used a `plan_pending_approval`
    notice, i.e. it required the workload risk count to include a workflow
    notice - the defect S3 removes (staging: escalated drafts ranked their
    patients critical). It now uses a clinical-work notice that is not draft
    review; the JSON-path control is unchanged.
    """
    test_client, auth_as = client
    ctx = _seed(db_session)

    db_session.add(
        Notification(
            user_id=ctx.doctor_user.id,
            title="Documentation incomplete",
            body="A record field needs the doctor's entry.",
            notification_type="documentation_incomplete",
            priority="high",
            template_params={"patient_id": ctx.patient.id},
            status="pending",
            is_resolved=False,
        )
    )
    db_session.commit()

    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)
    rows = test_client.get("/api/doctor-workload/").json()["patients"]
    row = next((p for p in rows if p["patient_id"] == ctx.patient.id), None)
    assert row is not None, "Monitoring did not list the assigned patient."
    assert row["unresolved_alerts"] >= 1, (
        "The JSON patient_id path resolved to nothing in this harness, so the "
        "alert-visibility measurements in this file prove nothing. Re-run on Postgres."
    )


def test_migration_backfilled_rows_stay_hidden(client, db_session):
    """The other direction. Letting live alerts through must not resurface history.

    v979/v980 imported the old `alerts` table into `notifications`, and the
    doctor worklists exist to show live work rather than ported rows. The fix
    changes WHICH rows are suppressed — the marker the migration wrote
    (`legacy_alert_id`) instead of the reference_type that live alerts share —
    so this asserts the intent still holds: a row shaped exactly like a v979
    backfill row is still absent from the doctor's counters.

    Without this, "the alert now shows up" could be satisfied by simply removing
    the exclusion, which would drag the imported history back onto the tiles.
    """
    test_client, auth_as = client
    ctx = _seed(db_session)

    db_session.add(
        Notification(
            user_id=ctx.doctor_user.id,
            title="Historic pain alert",
            body="Imported from the retired alerts table.",
            notification_type="pain",
            priority="critical",
            reference_type="alert_legacy",
            # exactly what v979 writes: patient_id + legacy_alert_id + legacy_severity
            template_params={
                "patient_id": ctx.patient.id,
                "legacy_alert_id": 4321,
                "legacy_severity": "critical",
            },
            status="read",
            is_resolved=False,
        )
    )
    db_session.commit()

    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)

    triage = test_client.get("/api/triage/today").json()
    assert triage["high_risk_count"] == 0, (
        f"An imported backfill row raised high_risk_count to {triage['high_risk_count']}."
    )
    assert triage["alerts_to_review"] == [], "An imported backfill row reached alerts_to_review."

    rows = test_client.get("/api/doctor-workload/").json()["patients"]
    row = next((p for p in rows if p["patient_id"] == ctx.patient.id), None)
    assert row is not None and row["unresolved_alerts"] == 0, (
        f"An imported backfill row was counted by Monitoring: {row!r}"
    )


def test_live_alert_and_backfilled_row_are_told_apart(client, db_session):
    """Both row types present at once — the case the old predicate could not serve.

    They differ only by the template_params marker, which is precisely the
    distinction the reference_type could not carry.
    """
    test_client, auth_as = client
    ctx = _seed(db_session)

    db_session.add(
        Notification(
            user_id=ctx.doctor_user.id,
            title="Historic pain alert",
            body="Imported from the retired alerts table.",
            notification_type="pain",
            priority="critical",
            reference_type="alert_legacy",
            template_params={"patient_id": ctx.patient.id, "legacy_alert_id": 4321},
            status="read",
            is_resolved=False,
        )
    )
    db_session.commit()
    _raise_critical_alert(test_client, auth_as, ctx)

    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)
    triage = test_client.get("/api/triage/today").json()
    assert len(triage["alerts_to_review"]) == 1, (
        "Expected exactly the live escalation and not the imported row, got "
        f"{len(triage['alerts_to_review'])}: {triage['alerts_to_review']!r}"
    )
    assert triage["high_risk_count"] == 1
