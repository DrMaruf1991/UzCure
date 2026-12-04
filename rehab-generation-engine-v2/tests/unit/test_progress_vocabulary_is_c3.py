"""C3 / F9 / A-FE-1: every value `progress_step` can hold is declared, and `phases`
is always three rows computed from the durable stage timeline, in flight too."""
from __future__ import annotations

import ast
import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.features.plan_generation.application.llm_functions import LayerOperation, LLMFunction
from app.features.plan_generation.domain.progress_steps import (
    PROGRESS_STEPS,
    phase_of_step,
    phases_for,
)
from app.features.plan_generation.infrastructure.stage_timeline import stage_timeline
from tests.pipeline_source import pipeline_repo_paths
from tests.fixture_schema import create_tables

REPO = Path(__file__).resolve().parents[2]
T0 = datetime(2026, 9, 8, 2, 49, 25, tzinfo=timezone.utc)
C3_STEPS = (
    "queued",
    "waiting_for_capacity",
    # A transient interruption: the job resumes on its own (decision D-1,
    # NEVER-FAIL-TRANSIENT; jobs/ai_service_wait).
    "waiting_for_ai_service",
    "prepare_case",
    "assess_patient_context",
    "check_readiness",
    "match_exercises",
    "retrieve_evidence",
    "author_grounded_rehabilitation_plan",
    # single_llm experiment: its one generative request (generation_strategy.py).
    "author_complete_plan_single_request",
    "validate_prescriptions",
    "verify_complete_artifact",
    "repair_rejected_artifact_paths",
    "recheck_repaired_artifact_paths",
    "bind_demonstrations",
    "prepare_review",
    "awaiting_restart",
    "resuming_after_restart",
    "presentations_incomplete",
    "done",
)
WRITERS = (
    *pipeline_repo_paths(),
    "app/features/plan_generation/infrastructure/job_repo.py",
    "app/features/plan_generation/jobs/recovery.py",
    "app/features/plan_generation/jobs/worker.py",
)
# The failure-injection gate's order (tests/gates/test_failure_injection_gate.py).
_RANK = {"pending": 0, "active": 1, "done": 2, "failed": 2, "skipped": 2}


def _strings(node):
    # Non-empty only: `progress_step=row.progress_step or ""` reads a row, it
    # persists nothing (job_repo._to_record).
    return {
        n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value
    }


def written_steps(path: Path) -> set[str]:
    """Every string a writer can put in `progress_step`."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg in {"step", "progress_step"}:
            found |= _strings(node.value)
        elif isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Attribute) and target.attr == "progress_step" for target in node.targets
        ):
            found |= _strings(node.value)
        elif isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if (isinstance(key, ast.Constant) and key.value == "progress_step") or (
                    isinstance(key, ast.Attribute) and key.attr == "progress_step"
                ):
                    found |= _strings(value)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "report":
            if node.args:
                found |= _strings(node.args[0])
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for arg, default in zip(node.args.kwonlyargs, node.args.kw_defaults):
                if arg.arg in {"step", "progress_step"} and default is not None:
                    found |= _strings(default)
    return found


def test_the_declared_vocabulary_is_exactly_c3():
    assert PROGRESS_STEPS == C3_STEPS


@pytest.mark.parametrize("writer", WRITERS)
def test_every_step_a_writer_can_persist_is_declared(writer):
    assert written_steps(REPO / writer) <= set(C3_STEPS)


def test_the_writer_scan_sees_every_shape_that_persists_a_step(tmp_path):
    writer = tmp_path / "writer.py"
    writer.write_text(
        "row.progress_step = 'a'\n"
        "query.update({'progress_step': 'b'})\n"
        "repo.update_progress(job_id=job, step='c')\n"
        "report('d')\n"
        "def claim(*, step='e'): ...\n",
        encoding="utf-8",
    )
    assert written_steps(writer) == {"a", "b", "c", "d", "e"}


def test_every_layer_the_candidate_reports_is_declared():
    # Provider-backed operations can name an enum value, which the scan
    # above cannot read (candidate_pipeline.py, report(LLMFunction.X.value)).
    layers = {function.value for function in LLMFunction} | {
        LayerOperation.BOUNDED_REPAIR.value, LayerOperation.BOUNDED_RECHECK.value}
    # Three production layers plus the single_llm experiment's one request
    # (owner, 2026-10-16; generation_strategy.py), which a three_stage job never dispatches.
    assert len(LLMFunction) == 4
    assert len(layers) == 6 and layers <= set(PROGRESS_STEPS)


def test_only_a_c3_layer_step_has_a_phase():
    # P1-T13: the incumbent's steps went with it. A historic row's step maps to
    # no phase; its dial reads from its status alone.
    from app.features.plan_generation.infrastructure.clinical_stages import CLINICAL_STAGE_ORDER
    assert {step for step in C3_STEPS if phase_of_step(step)} == set(CLINICAL_STAGE_ORDER) | {
        "repair_rejected_artifact_paths", "recheck_repaired_artifact_paths"
    }
    assert phase_of_step("claim_grounding") is None
    assert _states(phases_for("claim_grounding", "succeeded", [])) == ["done", "done", "done"]
    # Ruling 3: a failed incumbent job places no failure, so every phase reads skipped.
    assert _states(phases_for("claim_verification", "failed", [])) == ["skipped"] * 3


@pytest.fixture
def db():
    import app.models  # noqa: F401
    from app.models.plan_generation_call import PlanGenerationCall
    from app.models.plan_generation_event import PlanGenerationEvent
    from app.models.plan_generation_job import PlanGenerationJob

    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_tables(
        engine,
        [PlanGenerationJob.__table__, PlanGenerationCall.__table__, PlanGenerationEvent.__table__],
    )
    with sessionmaker(bind=engine)() as session:
        yield session
    engine.dispose()


def _call(db, *, stage, start_s, end_s=None, latency_ms=None, outcome="completed"):
    from app.models.plan_generation_call import PlanGenerationCall

    db.add(
        PlanGenerationCall(
            job_id="run",
            stage=stage,
            started_at=T0 + timedelta(seconds=start_s),
            ended_at=None if end_s is None else T0 + timedelta(seconds=end_s),
            latency_ms=latency_ms,
            outcome=outcome,
        )
    )
    db.commit()


def _states(rows):
    return [row["state"] for row in rows]


def _never_back(reads):
    for earlier, later in zip(reads, reads[1:]):
        for before, after in zip(earlier, later):
            assert _RANK[before] <= _RANK[after], (earlier, later)


def test_a_poll_mid_run_returns_three_phases(db):
    _call(db, stage="assess_patient_context", start_s=0, end_s=34, latency_ms=34_000)
    _call(db, stage="author_grounded_rehabilitation_plan", start_s=39)
    rows = phases_for(
        "author_grounded_rehabilitation_plan",
        "running",
        stage_timeline(db, job_id="run", job_status="running"),
    )
    assert [row["id"] for row in rows] == ["understanding", "constructing", "verifying"]
    assert _states(rows) == ["done", "active", "pending"]
    assert set(rows[0]) == {"id", "state", "started_at", "completed_at"}
    assert rows[0]["started_at"].startswith("2026-09-08T02:49:25")
    assert rows[0]["completed_at"].startswith("2026-09-08T02:49:59")
    assert rows[1]["started_at"].startswith("2026-09-08T02:50:04")
    assert rows[1]["completed_at"] is None


def test_retrieval_is_constructing_before_its_first_ledger_row(db):
    _call(db, stage="assess_patient_context", start_s=0, end_s=34, latency_ms=34_000)
    rows = phases_for("retrieve_evidence", "running", stage_timeline(db, job_id="run", job_status="running"))
    assert _states(rows) == ["done", "active", "pending"]


@pytest.mark.parametrize("step", ["repair_rejected_artifact_paths", "recheck_repaired_artifact_paths"])
def test_repair_and_independent_recheck_are_part_of_verifying(step):
    assert _states(phases_for(step, "running", [])) == ["done", "done", "active"]


def test_durable_recheck_never_marks_verifying_done_while_request_is_pending(db):
    _call(db, stage="verify_complete_artifact", start_s=0, end_s=20, latency_ms=20_000)
    _call(db, stage="repair_rejected_artifact_paths", start_s=21, end_s=30, latency_ms=9_000)
    _call(db, stage="recheck_repaired_artifact_paths", start_s=31)
    timeline = stage_timeline(db, job_id="run", job_status="running")
    rows = phases_for("recheck_repaired_artifact_paths", "running", timeline)
    assert len(rows) == 3
    assert _states(rows) == ["done", "done", "active"]
    assert rows[2]["completed_at"] is None
    assert _states(phases_for("resuming_after_restart", "queued", timeline)) == ["done", "done", "active"]


def test_a_queued_job_has_three_pending_phases():
    assert _states(phases_for("queued", "queued", [])) == ["pending", "pending", "pending"]


def test_a_restart_never_moves_the_dial_backwards(db):
    _call(db, stage="assess_patient_context", start_s=0, end_s=30, latency_ms=30_000)
    _call(db, stage="author_grounded_rehabilitation_plan", start_s=35, end_s=200, latency_ms=165_000)
    _call(db, stage="verify_complete_artifact", start_s=205)
    rows = phases_for("resuming_after_restart", "queued", stage_timeline(db, job_id="run", job_status="queued"))
    assert _states(rows) == ["done", "done", "active"]


def test_a_failed_run_marks_where_it_stopped_and_skips_the_rest(db):
    _call(db, stage="assess_patient_context", start_s=0, end_s=30, latency_ms=30_000)
    _call(db, stage="author_grounded_rehabilitation_plan", start_s=35, end_s=275, outcome="timeout")
    rows = phases_for(
        "author_grounded_rehabilitation_plan", "failed", stage_timeline(db, job_id="run", job_status="failed")
    )
    assert _states(rows) == ["done", "failed", "skipped"]


def test_a_crash_resume_that_fails_never_moves_the_dial_backwards(db):
    # One C2 episode: it crashed in verification, recovery requeued it, the
    # re-claim replayed layer 1, and recovery then failed it keeping the step.
    _call(db, stage="assess_patient_context", start_s=0, end_s=30, latency_ms=30_000)
    _call(db, stage="author_grounded_rehabilitation_plan", start_s=35, end_s=200, latency_ms=165_000)
    _call(db, stage="verify_complete_artifact", start_s=205)

    def read(step, status):
        return _states(phases_for(step, status, stage_timeline(db, job_id="run", job_status=status)))

    reads = [
        read("verify_complete_artifact", "running"),
        read("resuming_after_restart", "queued"),
        read("resuming_after_restart", "running"),
        read("assess_patient_context", "running"),
        read("assess_patient_context", "failed"),
    ]
    assert reads[-1] == ["done", "done", "failed"]
    _never_back(reads)


def test_a_resume_out_of_continuation_budget_fails_where_the_episode_got_to(db):
    # CANDIDATE_JOB_BUDGET_EXHAUSTED is written right after the claim, before any
    # layer reports (worker.py). The claim leaves the requeue's step, and the
    # episode's ledger places the stop; a step behind the ledger cannot pull it back.
    _call(db, stage="assess_patient_context", start_s=0, end_s=30, latency_ms=30_000)
    _call(db, stage="author_grounded_rehabilitation_plan", start_s=35, end_s=200, latency_ms=165_000)
    timeline = stage_timeline(db, job_id="run", job_status="failed")
    for step in ("resuming_after_restart", "assess_patient_context"):
        assert _states(phases_for(step, "failed", timeline)) == ["done", "failed", "skipped"], step


def test_a_manual_retry_starts_its_own_episode_on_the_dial(db):
    from app.features.plan_generation.infrastructure.stage_timeline import (
        stage_timeline_from_rows,
        stage_timeline_rows,
    )

    # Episode 1 reached verification; the manual retry (C5) re-authors, and its
    # calls are the rows above the call floor it recorded (C2).
    _call(db, stage="assess_patient_context", start_s=0, end_s=30, latency_ms=30_000)
    _call(db, stage="author_grounded_rehabilitation_plan", start_s=35, end_s=200, latency_ms=165_000)
    _call(db, stage="verify_complete_artifact", start_s=205, end_s=260, latency_ms=55_000)
    floor = max(row[0] for row in stage_timeline_rows(db, job_id="run"))

    def read(step, status):
        rows = stage_timeline_rows(db, job_id="run")
        return phases_for(
            step, status, stage_timeline_from_rows(rows, job_status=status, after_call_id=floor)
        )

    assert _states(read("queued", "queued")) == ["pending", "pending", "pending"]
    _call(db, stage="author_grounded_rehabilitation_plan", start_s=400)
    authoring = read("author_grounded_rehabilitation_plan", "running")
    assert _states(authoring) == ["done", "active", "pending"]
    assert authoring[1]["started_at"].startswith("2026-09-08T02:56:05")  # this episode's own start
    assert authoring[0]["started_at"] is None  # layer 1 replayed: no call in this episode
    assert _states(read("author_grounded_rehabilitation_plan", "failed")) == ["done", "failed", "skipped"]


def test_a_clinical_hold_keeps_the_rest_pending():
    # C3: a held job keeps its finished phases done and the rest pending.
    assert _states(phases_for("assess_patient_context", "needs_clinician_input", [])) == [
        "pending",
        "pending",
        "pending",
    ]
    assert _states(phases_for("verify_complete_artifact", "needs_clinician_input", [])) == [
        "done",
        "done",
        "pending",
    ]


@pytest.mark.parametrize("status", ["needs_clinician_input", "cancelled"])
def test_a_stop_after_layer_1_completed_keeps_understanding_done(db, status):
    _call(db, stage="assess_patient_context", start_s=0, end_s=30, latency_ms=30_000)
    rows = phases_for("assess_patient_context", status, stage_timeline(db, job_id="run", job_status=status))
    assert _states(rows) == ["done", "pending", "pending"]
    assert rows[0]["completed_at"].startswith("2026-09-08T02:49:55")


def test_a_hold_the_verifier_decided_keeps_every_finished_phase_done(db):
    _call(db, stage="assess_patient_context", start_s=0, end_s=30, latency_ms=30_000)
    _call(db, stage="author_grounded_rehabilitation_plan", start_s=35, end_s=200, latency_ms=165_000)
    _call(db, stage="verify_complete_artifact", start_s=205, end_s=260, latency_ms=55_000)
    timeline = stage_timeline(db, job_id="run", job_status="needs_clinician_input")
    assert _states(phases_for("verify_complete_artifact", "needs_clinician_input", timeline)) == [
        "done",
        "done",
        "done",
    ]


def test_a_cancelled_run_keeps_what_it_finished():
    assert _states(phases_for("author_grounded_rehabilitation_plan", "cancelled", [])) == [
        "done",
        "pending",
        "pending",
    ]


@pytest.mark.parametrize("status", ["succeeded", "approving", "approved", "rejected"])
def test_success_is_three_done_phases(status):
    assert _states(phases_for("done", status, [])) == ["done", "done", "done"]


def test_the_claim_leaves_the_requeues_lifecycle_step(db):
    # The claim writes no step (P2-T5 keys the retry reset on it): the requeue's
    # lifecycle step stands until the pipeline's first report names layer 1.
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
    from app.models.plan_generation_job import PlanGenerationJob

    db.add(
        PlanGenerationJob(
            id="claim",
            doctor_id=1,
            clinic_id=1,
            request_payload={},
            request_hash="claim",
            status="queued",
            progress_step="resuming_after_restart",
        )
    )
    db.commit()
    assert asyncio.run(SqlJobRepo(db).mark_running(job_id="claim", worker_id="w1")) is True
    db.expire_all()
    row = db.get(PlanGenerationJob, "claim")
    assert (row.status, row.progress_step) == ("running", "resuming_after_restart")


def test_the_route_computes_phases_from_the_durable_timeline():
    source = (REPO / "app/features/plan_generation/api/routes.py").read_text(encoding="utf-8")
    assert ("phases=phases_for(progress_step, record.status, episode, outcome=job_outcome, job_timeline=timeline)"
            in source)
    assert "progress_step = completion_progress_step(record.progress_step, record.status, completion)" in source
    assert "_server_authored_phases" not in source and "phases_reached" not in source
