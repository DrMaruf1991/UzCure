"""The doctor's activity is what they did, placed on the clinic's calendar.

Sources are the rows where the work already lives. `ai_audit_logs` is not one:
on 2026-09-23 it held only failed generations, which is why the old screen
showed a doctor nothing but their failures.
"""

import os
from datetime import date, datetime, timezone
from itertools import count

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "postgresql" not in os.environ.get("TEST_DATABASE_URL", ""),
        reason="the audit's foreign keys are only enforced on PostgreSQL",
    ),
]

from app.db.database import SessionLocal
from app.models.doctor_action import DoctorAction
from app.models.doctor_patient_assignment_event import DoctorPatientAssignmentEvent
from app.models.plan_generation_job import PlanGenerationJob
from app.models.rehab_plan import RehabPlan
from app.models.teleconsultation import TeleconsultSession
from app.services import doctor_audit_service as audit
from app.services.doctor_audit_service import DayRange, RangeError, activity_items, activity_summary, paginate, resolve_range
from tests.services.doctor_audit_world import build_world, tashkent

SEPTEMBER = DayRange(date(2026, 9, 1), date(2026, 9, 30))
_ids = count(1)  # not id(object()): CPython reuses a freed object's address, so those ids repeat


@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@pytest.fixture
def world(db):
    return build_world(db, assigned_at=tashkent(9, 2))


_SETTLED = {"succeeded", "approving", "approved", "rejected"}


def _settled_plan():
    """A settled job as the engine stores it: its completed plan AND the typed outcome its
    success write persists with it (v1218; the backfill classifies a missing result as
    draft_incomplete, so a settled job without a result and outcome never exists)."""
    from app.features.plan_generation.application.generation_outcome import terminal_outcome
    from tests.features.plan_generation.api.review_route_harness import plan

    result = plan()
    # The completion evidence the success write stamps (generation_completion).
    result.setdefault("__meta", {})["generation_completion"] = {"state": "complete"}
    return result, terminal_outcome(result)


def _job(db, world, *, status="succeeded", at=None, patient="default", doctor=None, clinic=None):
    result, outcome = _settled_plan() if status in _SETTLED else (None, None)
    job = PlanGenerationJob(
        id=f"job-{next(_ids)}",
        doctor_id=doctor or world.doctor,
        clinic_id=clinic or world.clinic,
        patient_id=world.patient if patient == "default" else patient,
        request_payload={"output_language": "en"},
        request_hash=f"hash-{next(_ids)}",
        status=status,
        result_json=result,
        outcome=outcome,
        created_at=at or tashkent(9, 10),
    )
    db.add(job)
    db.flush()
    return job


def _events(items):
    return sorted((i["event"], i["at"].date().isoformat()) for i in items)


def test_the_default_range_is_the_last_30_clinic_days(monkeypatch):
    monkeypatch.setattr(audit, "clinic_today", lambda: date(2026, 9, 23))
    assert resolve_range(None, None) == DayRange(date(2026, 8, 25), date(2026, 9, 23))


def test_from_after_to_is_refused():
    with pytest.raises(RangeError):
        resolve_range(date(2026, 9, 2), date(2026, 9, 1))


def test_366_days_is_allowed_and_367_is_refused():
    assert resolve_range(date(2025, 1, 1), date(2026, 1, 1)).start == date(2025, 1, 1)  # 366 days
    with pytest.raises(RangeError):
        resolve_range(date(2025, 1, 1), date(2026, 1, 2))


def test_each_source_becomes_one_item_at_its_own_time(db, world):
    _job(db, world, at=tashkent(9, 10))
    plan = RehabPlan(
        patient_id=world.patient, clinic_id=world.clinic, doctor_id=world.doctor, approved_by_id=world.doctor,
        diagnosis="x", diagnosis_hash="h" * 64, status="delivered",
        approved_at=tashkent(9, 11), activated_at=tashkent(9, 12), delivered_at=tashkent(9, 13),
    )
    db.add(plan)
    db.flush()
    db.add_all([
        TeleconsultSession(doctor_id=world.doctor, patient_id=world.patient, clinic_id=world.clinic,
                           session_code="s-done", status="completed", scheduled_at=tashkent(9, 5),
                           started_at=tashkent(9, 14, 10), ended_at=tashkent(9, 14, 11)),
        TeleconsultSession(doctor_id=world.doctor, patient_id=world.second_patient, clinic_id=world.clinic,
                           session_code="s-cancelled", status="cancelled", scheduled_at=tashkent(9, 18)),
        DoctorAction(patient_id=world.patient, plan_id=plan.id, clinic_id=None, doctor_id=world.doctor,
                     action_type="modify", rationale="r", created_at=datetime(2026, 9, 15, 7, tzinfo=timezone.utc)),
        DoctorPatientAssignmentEvent(assignment_id=world.assignment, doctor_id=world.doctor, patient_id=world.patient,
                                     clinic_id=world.clinic, event_type="paused", new_status="paused",
                                     happened_at=tashkent(9, 16)),
        DoctorPatientAssignmentEvent(assignment_id=world.assignment, doctor_id=world.doctor, patient_id=world.patient,
                                     clinic_id=world.clinic, event_type="assigned", new_status="active",
                                     happened_at=tashkent(9, 2)),
    ])
    db.flush()

    items = activity_items(db, doctor_id=world.doctor, clinic_id=world.clinic, rng=SEPTEMBER)

    assert _events(items) == sorted([
        ("patient_assigned", "2026-09-02"), ("patient_assigned", "2026-09-02"), ("patient_assigned", "2026-09-02"),
        ("plan_generation", "2026-09-10"),
        ("plan_approved", "2026-09-11"), ("plan_activated", "2026-09-12"), ("plan_delivered", "2026-09-13"),
        ("teleconsultation", "2026-09-14"),
        ("plan_modify", "2026-09-15"),
        ("assignment_paused", "2026-09-16"),
        ("teleconsultation", "2026-09-18"),  # scheduled, cancelled, never started: placed by scheduled_at
    ])
    assert items[0]["at"] >= items[-1]["at"], "newest first"
    job = next(i for i in items if i["event"] == "plan_generation")
    assert job["source"]["table"] == "plan_generation_jobs"
    assert job["patient"] == {"id": world.patient, "name": "Aziz Karimov"}


def test_another_doctor_and_another_clinic_are_invisible(db, world):
    _job(db, world, doctor=world.other_doctor)
    _job(db, world, clinic=world.other_clinic, patient=world.foreign_patient)

    items = activity_items(db, doctor_id=world.doctor, clinic_id=world.clinic, rng=SEPTEMBER)

    assert [i for i in items if i["event"] == "plan_generation"] == []
    assert world.foreign_patient not in {i["patient"]["id"] for i in items if i["patient"]}


def test_a_nameless_patient_and_a_patientless_job_still_render(db, world):
    _job(db, world, patient=None, status="failed")
    _job(db, world, patient=world.unnamed_patient, status="cancelled")

    items = activity_items(db, doctor_id=world.doctor, clinic_id=world.clinic, rng=SEPTEMBER)
    jobs = {i["status"]: i["patient"] for i in items if i["event"] == "plan_generation"}

    assert jobs["failed"] is None
    assert jobs["cancelled"] == {"id": world.unnamed_patient, "name": None}
    summary = activity_summary(db, items, doctor_id=world.doctor, clinic_id=world.clinic)
    assert summary["patients_seen"] == 3  # the three assigned in this clinic; None is not a patient


def test_generation_buckets_always_sum_to_the_total(db, world):
    for status in ("succeeded", "approved", "rejected", "needs_clinician_input", "failed", "cancelled"):
        _job(db, world, status=status, patient=None)
    _job(db, world, status="running", patient=world.second_patient)

    items = activity_items(db, doctor_id=world.doctor, clinic_id=world.clinic, rng=SEPTEMBER)
    # Unknown future status handling belongs to the summary boundary. The
    # current database correctly refuses an invented lifecycle status.
    items.append({"event": "plan_generation", "status": "a_new_status", "patient": None})
    generated = activity_summary(db, items, doctor_id=world.doctor, clinic_id=world.clinic)["plans_generated"]

    # S2: a settled job counts by its persisted typed outcome; the three settled jobs here are
    # completed plans, so the draft and technical-stop buckets are empty but present.
    assert generated == {"total": 8, "succeeded": 3, "draft_incomplete": 0, "stopped_technical": 0,
                         "needs_clinician_input": 1, "failed": 1, "cancelled": 1, "in_progress": 1, "other": 1}


def test_patients_seen_counts_the_whole_range_not_the_page(db, world):
    items = activity_items(db, doctor_id=world.doctor, clinic_id=world.clinic, rng=SEPTEMBER)
    summary = activity_summary(db, items, doctor_id=world.doctor, clinic_id=world.clinic)
    page = paginate(items, 1, 1)

    assert len(page["items"]) == 1 and page["total_pages"] == 3
    assert summary["patients_seen"] == 3
    assert summary["currently_assigned"] == 3


def test_days_are_cut_at_tashkent_midnight_not_utc(db, world):
    _job(db, world, status="failed", at=datetime(2026, 8, 31, 23, 30, tzinfo=timezone.utc))      # 1 Sep 04:30 Tashkent
    _job(db, world, status="cancelled", at=datetime(2026, 9, 30, 19, 30, tzinfo=timezone.utc))   # 1 Oct 00:30 Tashkent

    statuses = {i["status"] for i in activity_items(db, doctor_id=world.doctor, clinic_id=world.clinic, rng=SEPTEMBER)
                if i["event"] == "plan_generation"}

    assert statuses == {"failed"}


def test_a_teleconsult_counts_as_seeing_the_patient_only_once_it_started(db, world):
    """A patient's own request, a decline (stored as cancelled), a no-show or a later booking is not a visit."""
    for patient, status, day in ((world.patient, "pending", 12), (world.second_patient, "completed", 14),
                                 (world.unnamed_patient, "cancelled", 15)):
        db.add(TeleconsultSession(doctor_id=world.doctor, patient_id=patient, clinic_id=world.clinic,
                                  session_code=f"s-{status}", status=status, scheduled_at=tashkent(9, day)))
    db.flush()
    after_assignment = DayRange(date(2026, 9, 10), date(2026, 9, 30))  # the 2 Sep assignments fall outside

    items = activity_items(db, doctor_id=world.doctor, clinic_id=world.clinic, rng=after_assignment)
    summary = activity_summary(db, items, doctor_id=world.doctor, clinic_id=world.clinic)

    assert len([i for i in items if i["event"] == "teleconsultation"]) == 3, "every session stays listed"
    assert summary["patients_seen"] == 1

