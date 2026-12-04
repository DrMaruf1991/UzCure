"""UI-R7 + S3: one generation job is ONE actionable item on Doctor Today.

Staging, 2026-10-11 (payload `roots-ui/payloads/dashboard-doctor-today.json`,
host af85e149 + engine 61743d5; live probe staging-probes/UI-R7):
"Needs Attention Now" (blocks.needs_action) listed 12 rows for 6 plan jobs.
Every escalated job reaches the doctor as two notices, written by the
completion emitter (generation_notifications.queue_completion_notices):

  * plan_pending_approval  - tier 2, high, surface needs_action, dedup job:<id>
  * plan_requires_review   - tier 1, critical, surface critical, dedup
                             job:<id>:safety_gate, armed with an ack deadline

Today merged the `critical` and `needs_action` surfaces into one block and
listed every row. Plan Reviews listed the same 6 jobs a third time, and
Review Today carried two digests ("4 new alerts: 4 plan approval")
restating them (S3).

Invariant (UI-R7 + S3): one job is one actionable item for its doctor - its
Plan Reviews row, the single owner of draft review - and the severity of its
notices is an attribute of that row; draft-review notices and digests are
never items of their own; no block holds a subject twice; the workload risk
ranking never counts a workflow notice as clinical risk; counts, the capped
page and the attention set agree; distinct subjects (two jobs of one
patient, two alerts about one patient) are never merged. Both notices stay
in the history (inbox, push, escalation sweeper).

Rewritten 2026-10-11 for S3: the UI-R7 version of this file asserted the job
as ONE Needs Action row at critical. The S3 invariant (approval queue is the
single owner of draft review; workflow notices are not clinical risk)
supersedes that; the per-block subject guard is kept and still tested.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone

import pytest

from app.api.endpoints import doctor_workload as dw
from app.models.notification import (
    Notification,
    NotificationCoalesceQueue,
    NotificationDedupKey,
    NotificationDigestQueue,
)
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from app.services.doctor_today import build_doctor_today
from app.features.plan_generation.application.generation_outcome import COMPLETED_FOUR_LANGUAGE
from app.services.generation_notifications import queue_completion_notices
from tests.doctor_api_harness import alert, client, db_session, engine, seed_doctor  # noqa: F401
from tests.fixture_schema import create_tables, drop_tables

_EMITTER_TABLES = [
    NotificationCoalesceQueue.__table__,
    NotificationDigestQueue.__table__,
    NotificationDedupKey.__table__,
    PlanGenerationEvent.__table__,
]


@pytest.fixture
def world(db_session):
    create_tables(engine, _EMITTER_TABLES)
    try:
        yield db_session
    finally:
        db_session.rollback()
        drop_tables(engine, _EMITTER_TABLES)


def _escalated_result() -> dict:
    # The shape the worker persists for an escalated draft (staging jobs
    # 8b29f360, bdd24020, 092c21f0, 100cedf4 all carried escalation_level).
    return {
        "__meta": {
            "escalation_level": "escalated",
            "escalation_reasons": [{"code": "red_flag", "count": 2}],
        },
        "plan_metadata": {},
    }


def _succeeded_job(db, ctx, patient, job_id: str, result=None) -> None:
    db.add(
        PlanGenerationJob(
            id=job_id,
            doctor_id=ctx.doctor_user.id,
            patient_id=patient.id,
            clinic_id=ctx.clinic.id,
            status="succeeded",
            request_payload={},
            request_hash=job_id[:64],
            result_json=result if result is not None else _escalated_result(),
            created_at=datetime.now(timezone.utc),
        )
    )
    db.commit()


def _emit(db, ctx, patient, job_id: str, result=None) -> None:
    """The real completion emitter, exactly as the worker calls it."""
    result = result if result is not None else _escalated_result()
    _succeeded_job(db, ctx, patient, job_id, result)
    assert queue_completion_notices(
        db,
        job_id=job_id,
        doctor_id=ctx.doctor_user.id,
        patient_id=patient.id,
        result=result,
        # The engine emitter states what the run reached (typed outcome, engine S2).
        outcome=COMPLETED_FOUR_LANGUAGE,
    )
    db.commit()


def _today(db, ctx):
    return build_doctor_today(
        db,
        doctor_user_id=ctx.doctor_user.id,
        clinic_id=ctx.clinic.id,
        patient_ids=[p.id for p in ctx.patients],
    )


def _job_rows(db, ctx, job_id):
    return [
        n
        for n in db.query(Notification).filter(Notification.user_id == ctx.doctor_user.id).all()
        if (n.template_params or {}).get("job_id") == job_id
    ]


def _subject(db, item) -> tuple:
    """What a Today row is about, read from the stored row, not from the
    response: a plan-job notice is about its job (template_params.job_id,
    which every completion notice carries), a plan-review row is its job,
    anything else is its own row."""
    if item.get("source") == "plan_job":
        return ("plan_job", item["id"])
    if item.get("source") == "notification":
        row = db.get(Notification, item["id"])
        job_id = (row.template_params or {}).get("job_id") if row is not None else None
        if row is not None and row.reference_type == "plan_job" and job_id:
            return ("plan_job", job_id)
    return ("row", item.get("source"), item["id"])


def _items_for(db, today, job_id):
    """Every (block, item) on Today that is about `job_id`."""
    out = []
    for name, block in today["blocks"].items():
        items = block["items"] if isinstance(block, dict) else block
        for item in items:
            if _subject(db, item) == ("plan_job", job_id):
                out.append((name, item))
    return out


def test_an_escalated_job_is_one_plan_review_row_at_critical(world):
    ctx = seed_doctor(world, patients=1)
    (patient,) = ctx.patients
    job_id = "a" * 32
    _emit(world, ctx, patient, job_id)

    # The engine emitter stages ONE notice per job (engine S3), at the strongest kind that
    # applies; the dashboard projection below must still show it once, at critical.
    assert [n.notification_type for n in _job_rows(world, ctx, job_id)] == ["plan_requires_review"]

    today = _today(world, ctx)
    found = _items_for(world, today, job_id)
    assert [name for name, _ in found] == ["plan_reviews"], [
        (name, item["event_type"], item["severity"]) for name, item in found
    ]
    (_, row) = found[0]
    assert row["severity"] == "critical"
    assert row["deep_link"] == "/plans/jobs/" + job_id
    # A workflow notice is not an unacknowledged clinical alert.
    assert today["unacknowledged_critical"] == 0


def test_the_staging_dashboard_six_jobs_are_six_items_not_twenty(world):
    """Replay of staging patients 146-151: six escalated jobs (twelve notices on staging's engine,
    one per job from the engine S3 emitter), two digests. Before: 12 Needs Action + 6 Plan
    Reviews + 2 digest rows."""
    ctx = seed_doctor(world, patients=6)
    for index, patient in enumerate(ctx.patients):
        _emit(world, ctx, patient, f"{index:032x}")
    for count in (4, 2):
        world.add(
            Notification(
                user_id=ctx.doctor_user.id,
                patient_id=None,
                title=f"{count} new alerts",
                body=f"You have {count} important alerts: {count} plan approval.",
                notification_type="tier2_digest",
                category="review",
                priority="high",
            )
        )
    world.commit()
    # One notice per job (engine S3) plus the two digests.
    assert world.query(Notification).count() == 8

    today = _today(world, ctx)
    assert today["blocks"]["needs_action"] == []
    assert today["blocks"]["review_soon"] == []
    assert len(today["blocks"]["plan_reviews"]) == 6
    assert {r["severity"] for r in today["blocks"]["plan_reviews"]} == {"critical"}
    for index in range(6):
        assert len(_items_for(world, today, f"{index:032x}")) == 1


def test_a_routine_draft_is_one_row_at_its_notice_severity(world):
    ctx = seed_doctor(world, patients=1)
    (patient,) = ctx.patients
    _emit(world, ctx, patient, "e" * 32, result={"__meta": {}, "plan_metadata": {}})
    found = _items_for(world, _today(world, ctx), "e" * 32)
    assert [(name, item["severity"]) for name, item in found] == [("plan_reviews", "high")]


def test_no_block_holds_a_subject_twice(world):
    """The general invariant, over every block Today returns."""
    ctx = seed_doctor(world, patients=3)
    for index, patient in enumerate(ctx.patients):
        _emit(world, ctx, patient, f"{index + 40:032x}")
    blocks = _today(world, ctx)["blocks"]
    for name, block in blocks.items():
        items = block["items"] if isinstance(block, dict) else block
        subjects = Counter(_subject(world, item) for item in items)
        assert all(n == 1 for n in subjects.values()), (name, subjects)


def test_two_jobs_of_one_patient_stay_two_items(world):
    ctx = seed_doctor(world, patients=1)
    (patient,) = ctx.patients
    _emit(world, ctx, patient, "b" * 32)
    _emit(world, ctx, patient, "c" * 32)
    rows = _today(world, ctx)["blocks"]["plan_reviews"]
    assert sorted(r["id"] for r in rows) == ["b" * 32, "c" * 32]


def test_alerts_about_one_patient_are_not_merged(world):
    """A row that merely names the patient has no work-item subject: a blood
    pressure alert and a fall alert about one patient are two things to do."""
    ctx = seed_doctor(world, patients=1)
    (patient,) = ctx.patients
    alert(world, ctx, patient, reference_type="patient", reference_id=patient.id)
    alert(world, ctx, patient, reference_type="patient", reference_id=patient.id, reason="Fall")
    assert len(_today(world, ctx)["blocks"]["needs_action"]) == 2


def test_a_job_failure_notice_is_one_row_per_job(world):
    """Plan-job notices that are not draft review stay on Needs Action, one row
    per job, the most severe standing for it (UI-R7 guard)."""
    ctx = seed_doctor(world, patients=1)
    (patient,) = ctx.patients
    for priority in ("high", "critical"):
        world.add(
            Notification(
                user_id=ctx.doctor_user.id,
                patient_id=patient.id,
                title="Generation stopped",
                body="",
                notification_type="plan_generation_failed",
                category="needs_action",
                priority=priority,
                reference_type="plan_job",
                template_params={"job_id": "f" * 32},
            )
        )
    world.commit()
    rows = _today(world, ctx)["blocks"]["needs_action"]
    assert [(r["subject"]["id"], r["severity"]) for r in rows] == [("f" * 32, "critical")]


def test_workflow_notices_are_not_clinical_risk(world):
    """doctor_workload counted every unresolved notification as an alert: an
    escalated draft made its patient `critical` on the workload queue."""
    ctx = seed_doctor(world, patients=2)
    drafted, alerted = ctx.patients
    _emit(world, ctx, drafted, "9" * 32)
    alert(world, ctx, alerted)
    assert dw.explicit_alerts(world, [drafted.id, alerted.id]) == {alerted.id: (1, "critical")}


def test_the_cap_counts_items_and_the_counts_endpoint_agrees(world, client):
    test_client, auth_as = client
    ctx = seed_doctor(world, patients=21)
    for index, patient in enumerate(ctx.patients):
        _emit(world, ctx, patient, f"{index + 100:032x}")
    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)

    today = test_client.get("/api/doctor/today").json()
    counts = test_client.get("/api/doctor/today/counts").json()

    assert today["blocks"]["needs_action"] == []
    assert len(today["blocks"]["plan_reviews"]) == 20  # the cap
    assert counts["needs_action"] == 0
    assert counts["plan_reviews"] == 21
    assert counts["unacknowledged_critical"] == 0
    assert counts["needs_attention_patients"] == 21


def test_workflow_notices_are_not_triage_risk(world, client):
    """GET /api/triage/today counted an escalated draft's critical notice as a
    high-risk patient and an alert to review (same class as the workload)."""
    test_client, auth_as = client
    ctx = seed_doctor(world, patients=2)
    drafted, alerted = ctx.patients
    _emit(world, ctx, drafted, "8" * 32)
    alert(world, ctx, alerted)
    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)
    triage = test_client.get("/api/triage/today").json()
    assert triage["high_risk_count"] == 1
    assert [a["patient_id"] for a in triage["alerts_to_review"]] == [alerted.id]
