"""A technical stop never projects success: no stage DONE, no `completed` outcome,
no patient-information verdict (R19, R5, G - one root).

Staging job 05d9d0e9 attempt 3 (events 9107-9111): Assess active -> the
attempt stopped (GenerationDeadlineReached) -> the doctor draft entered review
-> Assess DONE (9108) and prepare_review active (9109), because
clinical_stages.advance_clinical_stage takes reaching the next boundary as proof
the previous stage returned; the job persisted `succeeded` with nothing typed
to say the run stopped. The draft's typed outcome now travels from the funnel
(doctor_draft) to the stage projection, the job read and the terminal event.

The live trace is replayed by the hermetic harness of
test_a_source_permission_hold_ends_truthfully_in_the_readers_language.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.jobs.ai_service_wait import WAIT_EVENT
from tests.features.plan_generation.jobs import test_a_source_permission_hold_ends_truthfully_in_the_readers_language as trace
from tests.features.plan_generation.jobs import test_an_ai_service_outage_waits_and_resumes as outage


def _last_attempt_stage_events(events):
    claims = [i for i, e in enumerate(events) if e[0] == "claimed"]
    tail = events[claims[-1] + 1:] if claims else events
    return [(m["stage"], m["state"]) for kind, _, m in tail if kind == "clinical_stage"]


def _terminal_meta(events):
    return next(m for kind, _, m in events if kind == "result_persisted")


async def test_the_live_trace_stops_its_stage_and_reports_a_technical_stop(monkeypatch, tmp_path):
    """OWNER CONTRACT (2026-10-10): the live permission refusal is a terminal
    technical stop at once - `failed`, never a `succeeded` row, never a stage
    projected DONE after it."""
    from app.features.plan_generation.application.generation_outcome import generation_outcome

    db, leaf, clock, _ = trace._wire(monkeypatch, tmp_path, "uz-cyrl")
    trace._seed(db.factory, "stop", "uz-cyrl")
    final, _ = await trace._run_until_terminal(db, clock, "stop", "uz-cyrl")
    assert not [e for e in final.events if e[0] == WAIT_EVENT], final.events
    assert final.status == "failed" and final.error == "SOURCE_PERMISSION_REQUIRED"
    assert generation_outcome(final.status, final.result) is None  # failed: no settled outcome
    assert not [e for e in final.events if e[0] == "result_persisted"], final.events
    stages = _last_attempt_stage_events(final.events)
    assert ("prepare_review", "active") not in stages, stages


async def test_a_completed_plan_is_completed_and_its_stages_done(monkeypatch, tmp_path):
    """The other direction: the success path is unchanged."""
    db, leaf, clock = outage.wire(monkeypatch, tmp_path)
    outage.seed(db.factory, "ok")
    await outage.attempt("ok")
    final = outage.state(db.factory, "ok")
    assert final.status == "succeeded" and final.result["phases"]
    stages = _last_attempt_stage_events(final.events)
    assert "stopped" not in {state for _, state in stages}, stages
    assert ("assess_patient_context", "done") in stages
    # Not a stop. This harness's plan carries no four-language completion evidence, so
    # under the persisted vocabulary (v1218, ROOT-LEDGER S2) it is a draft to complete,
    # never "completed" by status alone.
    assert _terminal_meta(final.events)["outcome"] == "draft_incomplete"


def test_the_live_event_shape_9107_to_9109(tmp_path):
    """Assess active; the attempt stops there; the draft enters review."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    import app.models  # noqa: F401
    from app.features.plan_generation.infrastructure.clinical_stages import advance_clinical_stage
    from app.models.plan_generation_event import PlanGenerationEvent
    from tests.fixture_schema import create_tables

    engine = create_engine(f"sqlite:///{tmp_path / 'e.db'}")
    create_tables(engine, [PlanGenerationEvent.__table__])
    with sessionmaker(bind=engine)() as db:
        db.add(PlanGenerationEvent(job_id="j", from_state="queued", to_state="running", event_type="claimed", meta={}))
        for stage in ("prepare_case", "assess_patient_context"):
            advance_clinical_stage(db, "j", stage)
            db.commit()
        advance_clinical_stage(db, "j", "prepare_review", preceding_stopped=True)
        db.commit()
        tail = [(e.meta["stage"], e.meta["state"]) for e in db.query(PlanGenerationEvent)
                .filter(PlanGenerationEvent.event_type == "clinical_stage").order_by(PlanGenerationEvent.id)][-2:]
        assert tail == [("assess_patient_context", "stopped"), ("prepare_review", "active")], tail
    engine.dispose()
