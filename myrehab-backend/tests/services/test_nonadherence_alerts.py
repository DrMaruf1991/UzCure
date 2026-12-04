"""C3 — non-adherence alerts, proven end-to-end against a real DB.

Covers the full proven chain:
  1. The missed-task sweeper flips overdue pending DailyTasks to 'missed'
     (idempotent — completed/skipped/already-missed untouched).
  2. The adherence detector reads DailyTask (NOT the old phantom PatientTask),
     and on 3+ missed tasks fires an `adherence_summary` event that the router
     fans out to BOTH the doctor (Notification) and the caregiver (CaregiverAlert).
  3. The missing-vitals detector alerts doctor + caregiver when an active-plan
     patient logged no PatientVitalSign today, and stays silent when one exists.
"""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.db.database import Base, engine, SessionLocal
from app.models.patient import Patient

from tests.support import ensure_plan_exercise, ensure_referenced_rows

# Postgres-only, and marked so the SQLite gate deselects it.
#
# It builds DailyTask rows, which carry a NOT NULL foreign key to plan_exercises.
# create_all_sqlite_safe omits 25 of the 185 tables — those whose PostgreSQL-only
# column types have no SQLite variant — so on SQLite the referenced table does
# not exist and the assertion could never be checked against it.
pytestmark = pytest.mark.integration
from app.models.rehab_plan import RehabPlan
from app.models.daily_task import DailyTask
from app.models.doctor_patient import DoctorPatient
from app.models.caregiver import CaregiverLink, CaregiverAlert
from app.models.notification import Notification
from app.models.patient_vital_sign import PatientVitalSign
from app.services.missed_task_sweeper import sweep_missed_tasks_sync, LOCAL_TZ
from app.services.notification_jobs import adherence_critical_detector_job
from app.services.missing_vitals_detector import missing_vitals_detector_job
from app.services.notification_router import notify_async


def _sqlite_buildable(table) -> bool:
    """A table is buildable on SQLite unless it has a column whose *compiled*
    type cannot render there. JSONB-with-sqlite-variant compiles fine; raw
    ARRAY / native UUID / JSONB-without-variant do not. We probe by attempting to
    compile each column's type for the sqlite dialect.
    """
    from sqlalchemy.dialects import sqlite as sqlite_dialect

    dialect = sqlite_dialect.dialect()
    for col in table.columns:
        try:
            col.type.compile(dialect=dialect)
        except Exception:
            return False
    return True


@pytest.fixture()
def db():
    # Build every model table that can compile on SQLite (skips the handful of
    # raw-ARRAY/UUID tables this suite never touches). This pulls in the full
    # transitive set the notification router needs (users, assignment events,
    # notification prefs, ...) without enumerating them by hand.
    import app.main  # noqa: F401 — registers every model on Base.metadata

    for table in Base.metadata.sorted_tables:
        if _sqlite_buildable(table):
            table.create(bind=engine, checkfirst=True)

    # Clear all tables before the test to ensure isolation
    with engine.begin() as conn:
        for table in reversed(Base.metadata.sorted_tables):
            if _sqlite_buildable(table):
                conn.execute(table.delete())

    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


def _doctor_and_patient(db, *, patient_uid, doctor_uid):
    ensure_referenced_rows(db, clinic_id=1, user_id=patient_uid)
    # The DoctorPatient row below points at doctor_uid, which is a users FK too.
    ensure_referenced_rows(db, user_id=doctor_uid, role="doctor")
    pat = Patient(user_id=patient_uid, clinic_id=1, enrollment_status="active")
    db.add(pat)
    db.flush()
    db.add(
        DoctorPatient(
            clinic_id=1, patient_id=pat.id, doctor_id=doctor_uid, role="specialist", status="active"
        )
    )
    return pat


def _caregiver_for(db, patient_id, *, alerts=True):
    link = CaregiverLink(
        patient_id=patient_id,
        caregiver_user_id=None,
        caregiver_name="Care Giver",
        relation_type="child",
        can_receive_alerts=alerts,
        is_active=True,
    )
    db.add(link)
    db.flush()
    return link


def _task(db, patient_id, plan_id, *, offset_days, status="pending"):
    db.add(
        DailyTask(
            patient_id=patient_id,
            plan_id=plan_id,
            plan_exercise_id=ensure_plan_exercise(db, plan_id=plan_id, clinic_id=1),
            clinic_id=1,
            # Use the sweeper's clinic-local "today" (Asia/Tashkent), not the
            # runner's UTC date — otherwise after ~19:00 UTC the two disagree by
            # a day and the offset_days=0 task is wrongly swept as missed.
            scheduled_date=datetime.now(LOCAL_TZ).date() + timedelta(days=offset_days),
            exercise_name="Quad sets",
            prescribed_sets=3,
            prescribed_reps=10,
            status=status,
        )
    )


# ───────────────────────── 1. SWEEPER ─────────────────────────


def test_sweeper_marks_overdue_pending_as_missed(db):
    pat = _doctor_and_patient(db, patient_uid=7101, doctor_uid=8101)
    plan = RehabPlan(patient_id=pat.id, clinic_id=1, status="active", diagnosis="Dx")
    db.add(plan)
    db.flush()
    # 3 overdue pending, 1 overdue completed (must stay), 1 today pending (must stay).
    _task(db, pat.id, plan.id, offset_days=-3)
    _task(db, pat.id, plan.id, offset_days=-2)
    _task(db, pat.id, plan.id, offset_days=-1)
    _task(db, pat.id, plan.id, offset_days=-1, status="completed")
    _task(db, pat.id, plan.id, offset_days=0)
    db.commit()

    flipped = sweep_missed_tasks_sync()
    # The sweeper is global; at least our 3 overdue pending flipped. Assert on
    # THIS plan's rows so the test is robust to any other data in the shared DB.
    assert flipped >= 3

    def _count(status):
        return (
            db.query(DailyTask)
            .filter(DailyTask.plan_id == plan.id, DailyTask.status == status)
            .count()
        )

    assert _count("missed") == 3
    assert _count("completed") == 1  # untouched
    assert _count("pending") == 1  # today's, untouched


def test_sweeper_is_idempotent(db):
    pat = _doctor_and_patient(db, patient_uid=7102, doctor_uid=8102)
    plan = RehabPlan(patient_id=pat.id, clinic_id=1, status="active", diagnosis="Dx")
    db.add(plan)
    db.flush()
    _task(db, pat.id, plan.id, offset_days=-2)
    db.commit()
    # First run flips at least our 1 overdue task; second run flips it again? No —
    # scope the check to this plan to stay robust against other rows in the DB.
    sweep_missed_tasks_sync()
    after_first = (
        db.query(DailyTask)
        .filter(DailyTask.plan_id == plan.id, DailyTask.status == "missed")
        .count()
    )
    assert after_first == 1
    # Second run must not change THIS plan's missed count (idempotent).
    sweep_missed_tasks_sync()
    after_second = (
        db.query(DailyTask)
        .filter(DailyTask.plan_id == plan.id, DailyTask.status == "missed")
        .count()
    )
    assert after_second == 1


# ───────────────── 2. DETECTOR → DOCTOR + CAREGIVER ─────────────────


def test_adherence_detector_alerts_doctor_and_caregiver(db):
    pat = _doctor_and_patient(db, patient_uid=7103, doctor_uid=8103)
    _caregiver_for(db, pat.id, alerts=True)
    plan = RehabPlan(patient_id=pat.id, clinic_id=1, status="active", diagnosis="Dx")
    db.add(plan)
    db.flush()
    # 3 missed tasks within the look-back window.
    _task(db, pat.id, plan.id, offset_days=-3, status="missed")
    _task(db, pat.id, plan.id, offset_days=-2, status="missed")
    _task(db, pat.id, plan.id, offset_days=-1, status="missed")
    db.commit()

    asyncio.run(adherence_critical_detector_job())

    # Doctor notification created.
    doc_notif = (
        db.query(Notification)
        .filter(
            Notification.user_id == 8103,
            Notification.notification_type == "adherence_summary",
        )
        .count()
    )
    assert doc_notif >= 1
    # Caregiver alert created (router fan-out).
    cg_alert = (
        db.query(CaregiverAlert)
        .filter(
            CaregiverAlert.patient_id == pat.id,
            CaregiverAlert.alert_type == "adherence_summary",
        )
        .count()
    )
    assert cg_alert >= 1


def test_adherence_detector_silent_below_threshold(db):
    pat = _doctor_and_patient(db, patient_uid=7104, doctor_uid=8104)
    _caregiver_for(db, pat.id, alerts=True)
    plan = RehabPlan(patient_id=pat.id, clinic_id=1, status="active", diagnosis="Dx")
    db.add(plan)
    db.flush()
    # Only 2 missed — below the 3 threshold.
    _task(db, pat.id, plan.id, offset_days=-2, status="missed")
    _task(db, pat.id, plan.id, offset_days=-1, status="missed")
    db.commit()

    asyncio.run(adherence_critical_detector_job())
    assert (
        db.query(Notification)
        .filter(Notification.user_id == 8104, Notification.notification_type == "adherence_summary")
        .count()
        == 0
    )


@pytest.mark.parametrize("event_type", ["medication_missed", "adherence_nudge"])
def test_legacy_patient_event_fans_out_to_each_caregiver_exactly_once(db, event_type):
    """One routed event must create one caregiver alert per eligible link.

    Legacy patient events pass through ``_dispatch_legacy``.  The async router
    used to fan out there and then fan out a second time after dispatch, creating
    byte-identical reminder rows in the same transaction.
    """
    pat = _doctor_and_patient(db, patient_uid=7110, doctor_uid=8110)
    link = _caregiver_for(db, pat.id, alerts=True)
    db.commit()

    result = asyncio.run(
        notify_async(
            db,
            event_type,
            patient_id=pat.id,
            title="Missed care task",
            body="The scheduled care task was not logged.",
            severity="normal",
            reference_type="daily_task",
            reference_id=991,
            dedup_ref_key=f"daily_task:991:{event_type}",
        )
    )

    rows = (
        db.query(CaregiverAlert)
        .filter(
            CaregiverAlert.caregiver_link_id == link.id,
            CaregiverAlert.alert_type == event_type,
        )
        .all()
    )
    assert result["errors"] == []
    assert len(rows) == 1


# ───────────────── 3. MISSING-VITALS → DOCTOR + CAREGIVER ─────────────────


def test_missing_vitals_alerts_doctor_and_caregiver(db):
    pat = _doctor_and_patient(db, patient_uid=7105, doctor_uid=8105)
    _caregiver_for(db, pat.id, alerts=True)
    db.add(RehabPlan(patient_id=pat.id, clinic_id=1, status="active", diagnosis="Dx"))
    db.commit()
    # No PatientVitalSign logged today.

    asyncio.run(missing_vitals_detector_job())

    doc = (
        db.query(Notification)
        .filter(
            Notification.user_id == 8105,
            Notification.notification_type == "vitals_missing",
        )
        .count()
    )
    cg = (
        db.query(CaregiverAlert)
        .filter(
            CaregiverAlert.patient_id == pat.id,
            CaregiverAlert.alert_type == "vitals_missing",
        )
        .count()
    )
    assert doc >= 1
    assert cg >= 1


def test_missing_vitals_silent_when_logged_today(db):
    pat = _doctor_and_patient(db, patient_uid=7106, doctor_uid=8106)
    _caregiver_for(db, pat.id, alerts=True)
    db.add(RehabPlan(patient_id=pat.id, clinic_id=1, status="active", diagnosis="Dx"))
    db.flush()
    # A vital reading WAS logged today.
    db.add(
        PatientVitalSign(
            patient_id=pat.id,
            systolic_bp=120,
            diastolic_bp=80,
            recorded_at=datetime.now(timezone.utc),
        )
    )
    db.commit()

    asyncio.run(missing_vitals_detector_job())
    assert (
        db.query(Notification)
        .filter(Notification.user_id == 8106, Notification.notification_type == "vitals_missing")
        .count()
        == 0
    )


def test_missing_vitals_silent_without_active_plan(db):
    pat = _doctor_and_patient(db, patient_uid=7107, doctor_uid=8107)
    _caregiver_for(db, pat.id, alerts=True)
    # No active plan at all → not expected to log → no alert.
    db.commit()

    asyncio.run(missing_vitals_detector_job())
    assert (
        db.query(Notification)
        .filter(Notification.user_id == 8107, Notification.notification_type == "vitals_missing")
        .count()
        == 0
    )
