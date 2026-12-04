"""S2 (host half): host readers branch on a job's typed outcome, never on status.

Staging 2026-10-11 (staging-probes/S2/before.txt): Today's Plan Reviews queue
offered jobs 61560468 and bbc6df55 as "Plan awaiting approval / pending
approval"; the job read's own `outcome` for both is `technical_stop` (no plan
was produced; bbc6df55 is the quota stop the engine's generation_outcome
module names). The audit activity summary counted all six generations as
`succeeded`. Both readers selected `status == "succeeded"`, which a technical
stop is stored as.

Invariant: a technical stop is never an approvable item (not in the queue,
its counts or the attention set); a draft that is not a completed plan is
never presented as ready; an unknown outcome is treated as not ready; the
audit counts a generation as succeeded only when it produced a plan.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from app.models.plan_generation_job import PlanGenerationJob
from app.services import doctor_audit_service as audit
from app.services.doctor_audit_service import DayRange, activity_summary
from app.services.doctor_today import build_doctor_today, doctor_today_counts, needs_attention_patient_ids
from tests.doctor_api_harness import db_session, seed_doctor  # noqa: F401


def _stopped() -> dict:
    """A technical stop as the worker persists it (doctor_draft cause)."""
    return {
        "verdict": "abstain_insufficient_evidence",
        "phases": [],
        "__meta": {"safety": {"doctor_draft": {"cause": "GENERATION_DRAFT_SERVICE_UNAVAILABLE"}}},
    }


def _completed() -> dict:
    """A completed four-language plan as the success write leaves it: the verified plan plus the
    completion evidence it stamps (generation_completion.record_generation_completion), which is
    what makes the engine's writer persist completed_four_language."""
    from tests.features.plan_generation.api.review_route_harness import plan

    result = plan()
    result.setdefault("__meta", {})["generation_completion"] = {"state": "complete"}
    return result


_DERIVE = object()


def _job(db, ctx, patient, job_id, result, status="succeeded", outcome=_DERIVE):
    """A settled job as the engine's success write stores it: the result AND its typed
    outcome (v1218), which host readers read; `outcome=None` is a row written before v1218."""
    from app.features.plan_generation.application.generation_outcome import terminal_outcome

    db.add(
        PlanGenerationJob(
            id=job_id,
            doctor_id=ctx.doctor_user.id,
            patient_id=patient.id,
            clinic_id=ctx.clinic.id,
            status=status,
            request_payload={},
            request_hash=job_id,
            result_json=result,
            outcome=terminal_outcome(result) if outcome is _DERIVE else outcome,
            created_at=datetime.now(timezone.utc),
        )
    )
    db.commit()


def _scope(ctx):
    return dict(
        doctor_user_id=ctx.doctor_user.id,
        clinic_id=ctx.clinic.id,
        patient_ids=[p.id for p in ctx.patients],
    )


def test_a_technical_stop_is_not_in_the_approval_queue(db_session):
    ctx = seed_doctor(db_session, patients=2)
    stopped, planned = ctx.patients
    _job(db_session, ctx, stopped, "stop-1", _stopped())
    _job(db_session, ctx, planned, "plan-1", _completed())

    rows = build_doctor_today(db_session, **_scope(ctx))["blocks"]["plan_reviews"]
    assert [(r["id"], r["outcome"], r["reason"]) for r in rows] == [
        ("plan-1", "completed", "pending approval")
    ]
    assert doctor_today_counts(db_session, **_scope(ctx))["plan_reviews"] == 1
    assert needs_attention_patient_ids(db_session, **_scope(ctx)) == {planned.id}


def test_a_draft_without_a_completed_plan_is_never_presented_as_ready(db_session):
    """Unknown or incomplete outcome: listed for the doctor to complete, never 'ready'."""
    ctx = seed_doctor(db_session, patients=1)
    _job(db_session, ctx, ctx.patients[0], "draft-1", {"plan_metadata": {}, "phases": []})
    (row,) = build_doctor_today(db_session, **_scope(ctx))["blocks"]["plan_reviews"]
    assert row["outcome"] == "draft_incomplete"
    assert row["reason"] == "draft_incomplete"
    assert row["title"] != "Plan awaiting approval"


def test_a_row_without_a_persisted_outcome_is_never_presented_as_ready(db_session):
    """A settled row written before v1218 carries no outcome: it is a draft to complete, even
    when its stored result looks complete (readers never re-derive from the result)."""
    ctx = seed_doctor(db_session, patients=1)
    _job(db_session, ctx, ctx.patients[0], "legacy-1", _completed(), outcome=None)
    (row,) = build_doctor_today(db_session, **_scope(ctx))["blocks"]["plan_reviews"]
    assert row["outcome"] == "draft_incomplete"


def test_the_audit_counts_a_technical_stop_as_a_stop(db_session):
    ctx = seed_doctor(db_session, patients=2)
    stopped, planned = ctx.patients
    _job(db_session, ctx, stopped, "stop-2", _stopped())
    _job(db_session, ctx, planned, "plan-2", _completed())
    today = datetime.now(timezone.utc).date()
    rng = DayRange(date(today.year, today.month, 1) if today.day > 1 else today, today)
    # The generation source of activity_items (the other sources' tables are
    # PostgreSQL-only in this harness).
    items = audit._generations(db_session, ctx.doctor_user.id, ctx.clinic.id, rng)
    for item in items:
        item["patient"] = {"id": item.pop("patient_id")}
    generated = activity_summary(
        db_session, items, doctor_id=ctx.doctor_user.id, clinic_id=ctx.clinic.id
    )["plans_generated"]
    assert generated["succeeded"] == 1
    assert generated["stopped_technical"] == 1
    assert generated["total"] == 2
