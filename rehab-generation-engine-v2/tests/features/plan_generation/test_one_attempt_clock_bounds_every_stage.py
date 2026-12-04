"""One attempt clock bounds every stage, on a virtual clock (decision D-1, 240 s).

A real CandidatePipeline run - the three logical calls, evidence, the bounded
repair and recheck, the technical recovery provider - over offline schema-driven
answers (tests/bench), with each stage's provider latency injected on a virtual
clock. Nothing sleeps: the clock every deadline reads
(dispatch_budget.monotonic) advances by the injected latency, and a call whose
latency exceeds the deadline it was given ends at that deadline with the
TimeoutError the routed leaf raises (openai_provider, asyncio.wait_for).

It proves, in all four languages:
  1. a normal case (the 2026-10-04 medians, and the measured maxima) finishes
     inside 240 s, verified;
  2. a slow provider at any stage ends the attempt typed at or before 240 s
     (grace 0 s here: the pipeline's own end; the worker's watchdog adds the
     stated 20 s finalization tail), never presented as verified;
  3. no stage is ever given more time than remains of the attempt.

And, for the worker, it reads the watchdog armed around one attempt
(`armed_watchdog_seconds`): the deadline plus the finalization tail.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.features.plan_generation.application import dispatch_budget
from app.features.plan_generation.application.dispatch_budget import (
    GENERATION_DEADLINE_SECONDS,
    GENERATION_FINALIZATION_RESERVE_SECONDS,
)
from tests.fixture_schema import create_tables
from tests.never_fail_support import no_authored_content

# The execution guardrail from its one owner (owner decision 2026-10-13: 240 s SLO, 360 s
# guardrail), never a literal that a decision change silently breaks.
DEADLINE = GENERATION_DEADLINE_SECONDS
LANGUAGES = ("en", "ru", "uz", "uz-cyrl")
MEDIAN = {  # 2026-10-04 corpus medians (24 staging + 4 live v2 jobs), seconds
    "assess_patient_context": 15.0,
    "author_grounded_rehabilitation_plan": 48.3,
    "verify_complete_artifact": 27.0,
    "repair_rejected_artifact_paths": 5.2,
    "recheck_repaired_artifact_paths": 7.1,
}
MEASURED_MAX = {  # the slowest completed call of each stage in that corpus
    "assess_patient_context": 28.6,
    "author_grounded_rehabilitation_plan": 80.3,
    "verify_complete_artifact": 36.3,
    "repair_rejected_artifact_paths": 11.6,
    "recheck_repaired_artifact_paths": 23.2,
}
FOREVER = 10_000.0


class VirtualClock:
    def __init__(self) -> None:
        self.now = 50_000.0
        self.pauses: list[float] = []

    def monotonic(self) -> float:
        return self.now

    async def pause(self, seconds: float) -> None:
        self.pauses.append(seconds)
        self.now += seconds
        await asyncio.sleep(0)


@dataclass
class Dispatch:
    stage: str
    deadline_s: float
    remaining_s: float  # seconds of the attempt left when it was dispatched
    took_s: float
    timed_out: bool


@dataclass
class LatencyLeaf:
    """The vendor leaf on the virtual clock: answers after the injected latency,
    or times out at the deadline it was given, exactly as the routed leaf does."""

    inner: object
    clock: VirtualClock
    deadline: float
    latency: dict[str, float]
    dispatches: list[Dispatch] = field(default_factory=list)

    async def call_with_tool(self, req):
        stage = str(req.generation_stage)
        remaining = self.deadline - self.clock.now
        took = float(self.latency.get(stage, 1.0))
        given = float(req.deadline_s)
        timed_out = took > given
        self.dispatches.append(Dispatch(stage, given, remaining, min(took, given), timed_out))
        self.clock.now += min(took, given)
        await asyncio.sleep(0)
        if timed_out:
            error = TimeoutError(f"generation exceeded per-call deadline of {given:.0f}s")
            error.deadline_ceiling_reached = False
            raise error
        return await self.inner.call_with_tool(req)


def _word(language: str) -> str:
    return "alfa" if language in {"en", "uz"} else "алфа"


async def run_attempt(monkeypatch, language: str, latency: dict[str, float]):
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.application.candidate_recovery import (
        CandidateRecoveryProvider,
    )
    from app.features.plan_generation.domain.patient_label_ambiguity import ambiguous_label_keys
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench import candidate_hooks
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
    from tests.bench.schema_double import SchemaDrivenProvider
    from tests.unit.test_candidate_three_stage_pipeline import CASE

    clock = VirtualClock()
    monkeypatch.setattr(dispatch_budget, "monotonic", clock.monotonic)
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    started = clock.now
    deadline = dispatch_budget.generation_deadline_monotonic(None)
    assert deadline == started + DEADLINE
    leaf = LatencyLeaf(
        SchemaDrivenProvider(hooks=dict(candidate_hooks.HOOKS), word=_word(language)),
        clock,
        deadline,
        latency,
    )
    keys = ambiguous_label_keys({"src-1": CASE})
    outcome = await CandidatePipeline(
        llm=CandidateRecoveryProvider(
            leaf, None, sleep=clock.pause, generation_deadline_monotonic=deadline
        ),
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
        generation_deadline_monotonic=deadline,
    ).run(
        case_text=CASE,
        target_language=language,
        source_ids=["src-1", "src-2"],
        accepted_withheld_label_lines=keys,
    )
    return outcome, leaf, clock.now - started


def assert_no_stage_got_more_than_remained(leaf: LatencyLeaf) -> None:
    assert leaf.dispatches, "no provider call was made; the test proves nothing"
    for call in leaf.dispatches:
        # What remains of the attempt, less the finalization reserve every call
        # leaves for the deterministic tail.
        assert call.deadline_s <= call.remaining_s - GENERATION_FINALIZATION_RESERVE_SECONDS + 1e-6, call
        assert call.deadline_s >= dispatch_budget.MIN_PROVIDER_CALL_SECONDS, call


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("profile", ["median", "measured_max"], ids=["median", "measured_max"])
async def test_a_normal_case_finishes_inside_the_attempt_deadline(monkeypatch, language, profile):
    latency = MEDIAN if profile == "median" else MEASURED_MAX
    outcome, leaf, elapsed = await run_attempt(monkeypatch, language, latency)
    assert outcome.disposition == "PROCEED", (outcome.failure, outcome.technical_failure)
    assert outcome.artifact is not None
    assert elapsed <= DEADLINE, elapsed
    stages = [call.stage for call in leaf.dispatches]
    for stage in (
        "assess_patient_context",
        "author_grounded_rehabilitation_plan",
        "verify_complete_artifact",
    ):
        assert stages.count(stage) == 1, stages
    assert not any(call.timed_out for call in leaf.dispatches)
    assert_no_stage_got_more_than_remained(leaf)


@pytest.mark.parametrize("language", LANGUAGES)
async def test_a_slow_case_that_fits_its_reserves_still_finishes(monkeypatch, language):
    """Every stage slower than anything measured, each still inside the share
    the later stages leave it: the plan is delivered, verified, inside 240 s."""
    latency = {
        "assess_patient_context": 90.0,
        "author_grounded_rehabilitation_plan": 95.0,
        "verify_complete_artifact": 40.0,
    }
    outcome, leaf, elapsed = await run_attempt(monkeypatch, language, latency)
    assert outcome.disposition == "PROCEED", (outcome.failure, outcome.technical_failure)
    assert elapsed <= DEADLINE, elapsed
    assert_no_stage_got_more_than_remained(leaf)


TYPED_TIMEOUTS = {"PROVIDER_TIMEOUT", "LLM_TIMEOUT", "GENERATION_DEADLINE_REACHED"}


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize(
    "slow_stage",
    [
        "assess_patient_context",
        "author_grounded_rehabilitation_plan",
        "verify_complete_artifact",
        "every_stage",
    ],
)
async def test_a_slow_provider_ends_the_attempt_typed_inside_the_deadline(
    monkeypatch, language, slow_stage
):
    latency = dict(MEDIAN)
    if slow_stage == "every_stage":
        latency = {stage: FOREVER for stage in MEDIAN}
    else:
        latency[slow_stage] = FOREVER
    outcome, leaf, elapsed = await run_attempt(monkeypatch, language, latency)
    # The pipeline's own end: inside the deadline, grace 0 s. The worker's
    # watchdog stands 20 s (GENERATION_FINALIZATION_TAIL_SECONDS) behind it.
    assert elapsed <= DEADLINE, elapsed
    assert outcome.disposition == "TECHNICAL_FAILURE", outcome.disposition
    # NEVER-FAIL (owner, 2026-10-04): a stopped run is handed to the doctor as a
    # signed draft that holds NO authored content - not a plan, never actionable.
    # The guarantee is the same as `artifact is None` was: nothing unverified is
    # presented; the draft names the AI interruption as its cause.
    assert no_authored_content(outcome.artifact), "an unverified plan was presented"
    if outcome.artifact is not None:
        assert outcome.artifact["draft"]["cause"] == "GENERATION_DRAFT_AI_REQUEST_FAILED"
        assert outcome.artifact["approval_state"] == "AWAITING_DOCTOR_REVIEW"
    assert (outcome.technical_failure or {}).get("code") in TYPED_TIMEOUTS, outcome.technical_failure
    assert any(call.timed_out for call in leaf.dispatches)
    assert_no_stage_got_more_than_remained(leaf)


async def test_a_late_repair_that_cannot_be_rechecked_is_withheld_not_verified(monkeypatch):
    """The verifier rejects a claim near the end of the attempt and the repair
    cannot finish: the rejected claim is withheld and named for the doctor; the
    rest of the plan is delivered (R5-04/L-33 handling), never as verified."""
    from tests.bench import candidate_hooks

    rejected: list[str] = []

    def verify_rejecting_one(req, value):
        answer = candidate_hooks.verify(req, value)
        verdicts = answer.get("verdicts") or []
        for row in verdicts:
            if str(row.get("claim_path", "")).startswith("statements."):
                row["verdict"] = "UNSUPPORTED"
                rejected.append(str(row["claim_path"]))
                break
        return answer

    monkeypatch.setitem(candidate_hooks.HOOKS, "verify_complete_artifact", verify_rejecting_one)
    latency = {
        "assess_patient_context": 90.0,
        "author_grounded_rehabilitation_plan": 95.0,
        "verify_complete_artifact": 36.0,
        "repair_rejected_artifact_paths": FOREVER,
    }
    outcome, leaf, elapsed = await run_attempt(monkeypatch, "en", latency)
    assert rejected, "the verifier rejected nothing; the test proves nothing"
    assert elapsed <= DEADLINE, elapsed
    assert_no_stage_got_more_than_remained(leaf)
    assert outcome.disposition == "PROCEED", (outcome.failure, outcome.technical_failure)
    assert set(rejected) <= set(outcome.withheld_paths), outcome.withheld_paths
    repair_gate = [g for g in outcome.gates if g.get("gate") == "repair"]
    assert repair_gate and repair_gate[-1]["decision"] in {"skipped", "not_completed"}, repair_gate


def worker_db(monkeypatch, tmp_path):
    """A file-backed SQLite job ledger every session of the run shares."""
    import app.models  # noqa: F401 - registers every table on Base.metadata
    from app.core import db_retry
    from app.db import database
    from app.features.plan_generation.jobs import worker
    from app.models.ai_audit_log import AIAuditLog
    from app.models.plan_generation_call import PlanGenerationCall
    from app.models.plan_generation_event import PlanGenerationEvent
    from app.models.plan_generation_job import AiSuggestedExercise, PlanGenerationJob

    engine = create_engine(
        f"sqlite:///{tmp_path / 'outage.db'}", connect_args={"check_same_thread": False}
    )
    # The checkpoint entry table is created with the jobs table (after_create).
    tables = [
        PlanGenerationJob.__table__,
        PlanGenerationCall.__table__,
        PlanGenerationEvent.__table__,
        AiSuggestedExercise.__table__,
        AIAuditLog.__table__,
    ]
    try:
        from app.models.llm_usage_log import LLMUsageLog

        tables.append(LLMUsageLog.__table__)
    except Exception:  # pragma: no cover
        pass
    create_tables(engine, tables)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(database, "SessionLocal", factory)
    monkeypatch.setattr(worker, "SessionLocal", factory)
    monkeypatch.setattr(db_retry, "_OUTAGE_DELAYS_S", (0, 0))
    from app.services import generation_notifications

    monkeypatch.setattr(generation_notifications, "queue_completion_notices", lambda *a, **k: True)
    return SimpleNamespace(engine=engine, factory=factory)


async def armed_watchdog_seconds(monkeypatch, tmp_path, language: str) -> float:
    """The timeout the real worker arms around one attempt's pipeline run."""
    from app.features.plan_generation.jobs import worker
    from tests.features.plan_generation.jobs.real_worker_harness import (
        PAYLOAD,
        RecordedLeaf,
        good_outcome,
        patch_pipeline,
        seed_job,
    )
    db = worker_db(monkeypatch, tmp_path)
    job_id = f"watchdog-{language}"
    seed_job(db.factory, job_id)
    # A real queued interval must be deducted before the worker arms its timeout.
    from datetime import timedelta
    from app.models.plan_generation_job import PlanGenerationJob
    with db.factory() as session:
        row = session.get(PlanGenerationJob, job_id)
        row.created_at -= timedelta(seconds=30)
        session.commit()
    armed: list[float] = []
    real_wait_for = asyncio.wait_for

    async def recording_wait_for(aw, timeout=None, **kw):
        code = getattr(aw, "cr_code", None)
        if code is not None and code.co_name == "_pipeline":
            armed.append(float(timeout))
        return await real_wait_for(aw, timeout, **kw)

    async def script(llm, report):
        return good_outcome()

    patch_pipeline(monkeypatch, RecordedLeaf(), script)
    monkeypatch.setattr(worker.asyncio, "wait_for", recording_wait_for)
    await worker._run_job(job_id=job_id, payload={**PAYLOAD, "output_language": language})
    monkeypatch.setattr(worker.asyncio, "wait_for", real_wait_for)
    assert len(armed) == 1, armed
    return armed[0]


@pytest.mark.parametrize("language", LANGUAGES)
async def test_worker_deducts_queue_time_and_adds_no_finalization_extension(monkeypatch, tmp_path, language):
    watchdog = await armed_watchdog_seconds(monkeypatch, tmp_path, language)
    assert 0 < watchdog <= DEADLINE - 30, watchdog
