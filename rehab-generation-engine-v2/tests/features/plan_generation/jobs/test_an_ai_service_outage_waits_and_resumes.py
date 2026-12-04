"""A failed AI request ends the job in one attempt; nothing is bought again.

Owner's three-call contract (2026-10-09): a generation makes exactly three paid
requests - ASSESS, AUTHOR, VERIFY - each once. A provider refusal, a 429, a
per-call timeout or a degenerate stream is not retried and is not waited out:
the job ends honestly as the doctor's draft, the cause named
(GENERATION_DRAFT_AI_REQUEST_FAILED), and no later attempt - even with the
provider back - buys a request after the failed one. A read-only evidence
source that is unreachable is an explicit gap of its question, not a stop.
The waiting state survives only for a restart (PROCESS_RESTART): a stale lease
resumes inside the original submission deadline, and only after its backoff.

The real worker, checkpoint and write-ahead call ledger run over offline
schema-driven answers. Per-call slowness is injected on a virtual monotonic
clock; no external provider or sleep is used.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application import dispatch_budget
from app.features.plan_generation.jobs import worker
from tests.features.plan_generation.test_one_attempt_clock_bounds_every_stage import worker_db
try:
    from app.features.plan_generation.jobs.ai_service_wait import (
        WAIT_EVENT,
        WAIT_STEP,
        backoff_seconds,
        not_yet_due,
    )
except ImportError:  # a build before the waiting state: every test fails on its own assertion
    WAIT_EVENT = WAIT_STEP = "waiting_for_ai_service"
    backoff_seconds = not_yet_due = None

CALL_STAGES = (
    "assess_patient_context",
    "author_grounded_rehabilitation_plan",
    "verify_complete_artifact",
)


class Unavailable(Exception):
    """A provider refusal as the SDK raises it: HTTP 503, nothing generated."""

    status_code = 503


class VirtualClock:
    """One virtual clock for both views of the submission deadline: the monotonic
    one every call reads, and the wall instant a new attempt maps the persisted
    deadline against. Advancing only the first gave every new attempt a fresh
    240 s (a resume production cannot take: preview 9671242, e4c8113)."""

    def __init__(self) -> None:
        self.now = 80_000.0
        self._start, self._wall = self.now, datetime.now(timezone.utc)

    def monotonic(self) -> float:
        return self.now

    def wall(self) -> datetime:
        return self._wall + timedelta(seconds=self.now - self._start)


class OutageLeaf:
    """The vendor leaf: down for the first `down` dispatches of `stage`, and
    `slow` seconds slow for the first `slow_calls` dispatches of `slow_stage`,
    on the virtual clock; otherwise it answers from the schema."""

    def __init__(self, inner, clock, *, stage=None, down=0, slow_stage=None, slow=0.0, slow_calls=0):
        self.inner, self.clock = inner, clock
        self.stage, self.down = stage, down
        self.slow_stage, self.slow, self.slow_calls = slow_stage, slow, slow_calls
        self.answered: list[str] = []
        self.refused: list[str] = []
        self.timed_out: list[str] = []

    async def call_with_tool(self, req):
        stage = str(req.generation_stage)
        await asyncio.sleep(0)
        if stage == self.stage and self.down > 0:
            self.down -= 1
            self.refused.append(stage)
            raise Unavailable("service unavailable")
        if stage == self.slow_stage and self.slow_calls > 0:
            self.slow_calls -= 1
            if self.slow > float(req.deadline_s):
                self.clock.now += float(req.deadline_s)
                self.timed_out.append(stage)
                raise TimeoutError(f"exceeded per-call deadline of {req.deadline_s:.0f}s")
            self.clock.now += self.slow
        self.clock.now += 5.0
        self.answered.append(stage)
        return await self.inner.call_with_tool(req)


def wire(monkeypatch, tmp_path, **leaf_kw):
    from app.features.plan_generation.application import candidate_recovery
    from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench import candidate_hooks
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
    from tests.bench.schema_double import SchemaDrivenProvider

    db = worker_db(monkeypatch, tmp_path)
    clock = VirtualClock()
    monkeypatch.setattr(dispatch_budget, "monotonic", clock.monotonic)
    monkeypatch.setattr(dispatch_budget, "wall_clock", clock.wall)
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    # The recovery pause is jittered real time; zero keeps the test off the wall clock.
    monkeypatch.setattr(candidate_recovery, "_jittered", lambda seconds: 0.0)
    leaf = OutageLeaf(SchemaDrivenProvider(hooks=dict(candidate_hooks.HOOKS), word="alfa"), clock, **leaf_kw)
    # The bench bundle, with its privacy rule naming the provider the worker
    # dispatches to ("openai"), so layer 1 may receive the case.
    policy = bundle_from_payload(
        {
            **BENCH_POLICY_PAYLOAD,
            "provider_privacy_policies": [
                {**row, "provider": "openai"}
                for row in BENCH_POLICY_PAYLOAD["provider_privacy_policies"]
            ],
        }
    )
    monkeypatch.setattr(worker, "build_llm_provider", lambda: RecordingLLMProvider(leaf))
    monkeypatch.setattr(worker, "_candidate_policy", lambda: policy)
    monkeypatch.setattr(worker, "build_evidence_retriever", lambda *a, **k: BenchEvidence())
    monkeypatch.setattr(worker, "SqlExerciseRepo", lambda db, *, permission_use=None: BenchExerciseRepo(pool=bench_pool(24)))
    # No provider-config table here: the model the deployment routes, as configured.
    monkeypatch.setattr(worker, "resolve_timeout_budget", lambda: ("bench", (260, 200), "derived"))
    return db, leaf, clock


def payload():
    from app.features.plan_generation.domain.patient_label_ambiguity import ambiguous_label_keys
    from tests.unit.test_candidate_three_stage_pipeline import CASE

    return {
        "doctor_id": 1,
        "clinic_id": 1,
        "case_history_text": CASE,
        "output_language": "en",
        # The doctor's decision on the case's demographic label line, as the
        # composer records it (admission refuses an undecided one).
        "withhold_ambiguous_label_lines": list(ambiguous_label_keys({"case_history": CASE})),
    }


def seed(factory, job_id):
    from app.models.plan_generation_job import PlanGenerationJob

    with factory() as s:
        s.add(
            PlanGenerationJob(
                id=job_id,
                doctor_id=1,
                clinic_id=1,
                status="queued",
                progress_step="queued",
                request_payload=payload(),
                request_hash=job_id,
                created_at=datetime.now(timezone.utc),
            )
        )
        s.commit()


def state(factory, job_id):
    from app.models.plan_generation_call import PlanGenerationCall
    from app.models.plan_generation_event import PlanGenerationEvent
    from app.models.plan_generation_job import PlanGenerationJob
    from app.features.plan_generation.infrastructure.job_deadline import deadline_for_row

    with factory() as s:
        job = s.get(PlanGenerationJob, job_id)
        events = [
            (e.event_type, e.to_state, e.meta)
            for e in s.query(PlanGenerationEvent)
            .filter(PlanGenerationEvent.job_id == job_id)
            .order_by(PlanGenerationEvent.id)
        ]
        calls = [
            (c.stage, c.outcome)
            for c in s.query(PlanGenerationCall)
            .filter(PlanGenerationCall.job_id == job_id)
            .order_by(PlanGenerationCall.id)
        ]
        return SimpleNamespace(
            status=job.status, step=job.progress_step, error=job.error_code, events=events, calls=calls,
            deadline=deadline_for_row(job), result=job.result_json,
        )


async def attempt(job_id):
    await worker._run_job(job_id=job_id, payload=payload())


def assert_never_failed(snapshot):
    assert snapshot.status != "failed", (snapshot.error, snapshot.events)
    assert not [e for e in snapshot.events if e[1] == "failed"], snapshot.events


def completed_per_stage(snapshot):
    return {stage: sum(1 for s, o in snapshot.calls if s == stage and o == "completed") for stage in CALL_STAGES}


def assert_draft_for_failed_request(snapshot):
    """The honest end of a generation whose AI request failed: delivered to the
    doctor as a draft that presents nothing as verified and names the cause."""
    # The saved draft stays `succeeded`, but its row names the stop (staging
    # bbc6df55, 2026-10-10): never a bare success to a reader of the row.
    assert (snapshot.status, snapshot.step) == ("succeeded", "done"), (snapshot.error, snapshot.events)
    assert str(snapshot.error or "").startswith("GENERATION_DRAFT_"), (snapshot.error, snapshot.events)
    assert_never_failed(snapshot)
    assert not [e for e in snapshot.events if e[0] == WAIT_EVENT], snapshot.events
    persisted = [e[2] for e in snapshot.events if e[0] == "result_persisted"]
    assert len(persisted) == 1 and persisted[0]["outcome"] == "stopped_technical", persisted  # v1218 vocabulary (S2)
    assert snapshot.result["phases"] == []
    assert snapshot.result["is_actionable"] is False
    assert "GENERATION_DRAFT_AI_REQUEST_FAILED" in [f["code"] for f in snapshot.result["findings"]]


@pytest.mark.parametrize("refusals", [0, 1])
async def test_a_refused_author_request_ends_the_job_as_a_draft_and_is_never_bought_again(
    monkeypatch, tmp_path, refusals
):
    # Authoring is refused (503) `refusals` times; the assessment completed
    # before. With no refusal the plan is delivered from three requests.
    db, leaf, clock = wire(monkeypatch, tmp_path, stage="author_grounded_rehabilitation_plan", down=refusals)
    seed(db.factory, "outage")
    original_deadline = state(db.factory, "outage").deadline
    await attempt("outage")
    first = state(db.factory, "outage")
    assert first.deadline == original_deadline
    if not refusals:
        assert first.status == "succeeded", (first.error, first.events)
        assert_never_failed(first)
        assert completed_per_stage(first) == {stage: 1 for stage in CALL_STAGES}, first.calls
        assert len(first.calls) == 3
        return
    # One dispatch of the refused request, no technical retry, and no VERIFY.
    assert leaf.refused == ["author_grounded_rehabilitation_plan"]
    assert first.calls == [
        ("assess_patient_context", "completed"),
        ("author_grounded_rehabilitation_plan", "provider_error"),
    ]
    assert_draft_for_failed_request(first)
    # The provider is back; the job is terminal and a stray attempt buys nothing.
    await attempt("outage")
    again = state(db.factory, "outage")
    assert again.calls == first.calls and again.events == first.events
    assert leaf.answered == ["assess_patient_context"]


async def test_restored_availability_never_buys_a_request_after_the_failed_one(monkeypatch, tmp_path):
    db, leaf, clock = wire(monkeypatch, tmp_path, stage="author_grounded_rehabilitation_plan", down=6)
    seed(db.factory, "capped-outage")
    original_deadline = state(db.factory, "capped-outage").deadline
    for _ in range(3):
        await attempt("capped-outage")
    ended = state(db.factory, "capped-outage")
    assert_draft_for_failed_request(ended)
    assert len(ended.calls) == 2  # one assessment plus the one refused author request
    assert len(leaf.refused) == 1
    assert completed_per_stage(ended) == {CALL_STAGES[0]: 1, CALL_STAGES[1]: 0, CALL_STAGES[2]: 0}
    leaf.down = 0  # Even restored availability does not authorize another request.
    await attempt("capped-outage")
    after = state(db.factory, "capped-outage")
    assert after.calls == ended.calls
    assert after.deadline == ended.deadline == original_deadline
    assert leaf.answered == [CALL_STAGES[0]]


async def test_an_author_request_cut_at_its_deadline_ends_the_job_as_a_draft_in_one_attempt(
    monkeypatch, tmp_path
):
    # Authoring outlasts everything the attempt can give it: the call is cut at
    # its deadline on the virtual clock and is never repeated. The job does not
    # wait for a second attempt; it delivers the doctor a draft within the
    # immutable submission deadline (v1188).
    db, leaf, clock = wire(
        monkeypatch,
        tmp_path,
        slow_stage="author_grounded_rehabilitation_plan",
        slow=10_000.0,
        slow_calls=1,
    )
    seed(db.factory, "deadline")
    started = clock.now
    await attempt("deadline")
    final = state(db.factory, "deadline")
    assert clock.now - started <= dispatch_budget.GENERATION_DEADLINE_SECONDS, clock.now - started
    assert leaf.timed_out == ["author_grounded_rehabilitation_plan"]
    assert final.calls == [
        ("assess_patient_context", "completed"),
        ("author_grounded_rehabilitation_plan", "timeout"),
    ]
    assert_draft_for_failed_request(final)
    await attempt("deadline")
    assert state(db.factory, "deadline").calls == final.calls
    assert leaf.answered == ["assess_patient_context"]


def _restarted_job(db, job_id):
    """A running job whose worker died: its lease is stale, its deadline open."""
    from app.features.plan_generation.jobs import recovery
    from app.features.plan_generation.jobs.identity import HEARTBEAT_STALE_SECONDS
    from app.models.plan_generation_job import PlanGenerationJob

    now = datetime.now(timezone.utc)
    with db.factory() as s:
        s.add(
            PlanGenerationJob(
                id=job_id,
                doctor_id=1,
                clinic_id=1,
                status="running",
                progress_step="author_grounded_rehabilitation_plan",
                request_payload=payload(),
                request_hash=job_id,
                worker_id="host:1:dead",
                heartbeat_at=now - timedelta(seconds=HEARTBEAT_STALE_SECONDS + 10),
                attempt_count=recovery.MAX_ATTEMPTS,
                created_at=now,
                generation_deadline_at=now + timedelta(seconds=240),
            )
        )
        s.commit()
    with db.factory() as s:
        return recovery.recover_orphaned_jobs(s, schedule=lambda *a: None, statuses=("running",))


async def test_a_waiting_job_is_claimed_only_after_its_backoff(monkeypatch, tmp_path):
    # The one remaining wait is a restart's (PROCESS_RESTART): it still holds
    # the job off the queue until its backoff has passed.
    db = worker_db(monkeypatch, tmp_path)
    result = _restarted_job(db, "backoff")
    assert result.waiting == ["backoff"], result
    snapshot = state(db.factory, "backoff")
    assert (snapshot.status, snapshot.step) == ("queued", WAIT_STEP)
    wait = [e for e in snapshot.events if e[0] == WAIT_EVENT][-1][2]
    assert wait["code"] == "PROCESS_RESTART"
    retry_at = datetime.fromisoformat(wait["retry_at"])
    with db.factory() as s:
        assert not_yet_due(s, ["backoff"], now=retry_at - timedelta(seconds=1)) == {"backoff"}
        assert not_yet_due(s, ["backoff"], now=retry_at + timedelta(seconds=1)) == set()
    assert worker._queued_jobs() == [], "a waiting job was offered before its backoff"
    assert backoff_seconds(1) == 15.0 and backoff_seconds(10) == 300.0


class RateLimited(Exception):
    """HTTP 429 as the SDK raises it."""

    status_code = 429


def _degenerate():
    from app.features.plan_generation.domain.errors import DegenerateOutputError

    return DegenerateOutputError("whitespace run", elapsed_s=1.0) if _accepts_elapsed() else DegenerateOutputError("whitespace run")


def _accepts_elapsed() -> bool:
    import inspect

    from app.features.plan_generation.domain.errors import DegenerateOutputError

    try:
        return "elapsed_s" in inspect.signature(DegenerateOutputError.__init__).parameters
    except (TypeError, ValueError):
        return False


class RaisingLeaf(OutageLeaf):
    """Raises `make()` for the first `times` dispatches of `stage`."""

    def __init__(self, inner, clock, *, stage, times, make):
        super().__init__(inner, clock)
        self.raise_stage, self.times, self.make = stage, times, make

    async def call_with_tool(self, req):
        if str(req.generation_stage) == self.raise_stage and self.times > 0:
            self.times -= 1
            self.refused.append(self.raise_stage)
            await asyncio.sleep(0)
            raise self.make()
        return await super().call_with_tool(req)


@pytest.mark.parametrize(
    "cause, make, outcome",
    [
        ("rate_limited_429", lambda: RateLimited("slow down"), "provider_error"),
        ("provider_timeout", lambda: TimeoutError("per-call deadline"), "timeout"),
        ("degenerate_stream", _degenerate, "degenerate"),
    ],
)
async def test_every_provider_cause_ends_the_job_as_a_draft_without_a_second_request(
    monkeypatch, tmp_path, cause, make, outcome
):
    db, leaf, clock = wire(monkeypatch, tmp_path)
    raising = RaisingLeaf(leaf.inner, clock, stage="verify_complete_artifact", times=2, make=make)
    from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider

    monkeypatch.setattr(worker, "build_llm_provider", lambda: RecordingLLMProvider(raising))
    seed(db.factory, cause)
    await attempt(cause)
    first = state(db.factory, cause)
    # VERIFY failed once with its true cause; ASSESS and AUTHOR stand, each once.
    assert first.calls == [
        ("assess_patient_context", "completed"),
        ("author_grounded_rehabilitation_plan", "completed"),
        ("verify_complete_artifact", outcome),
    ]
    assert raising.refused == ["verify_complete_artifact"]
    # The unverified authored plan is withheld, never delivered as a plan.
    assert_draft_for_failed_request(first)
    await attempt(cause)
    again = state(db.factory, cause)
    assert again.calls == first.calls
    assert raising.refused == ["verify_complete_artifact"]


async def test_an_evidence_source_outage_is_an_explicit_gap_and_the_plan_is_delivered(monkeypatch, tmp_path):
    from app.features.plan_generation.domain.errors import EvidenceSourceUnreachable
    from tests.bench.fixtures import BenchEvidence

    db, leaf, clock = wire(monkeypatch, tmp_path)
    down = {"left": 1}

    class FlakyEvidence(BenchEvidence):
        async def retrieve(self, query):
            if down["left"] > 0:
                down["left"] -= 1
                raise EvidenceSourceUnreachable("PubMed unreachable")
            return await super().retrieve(query)

    monkeypatch.setattr(worker, "build_evidence_retriever", lambda *a, **k: FlakyEvidence())
    seed(db.factory, "evidence")
    await attempt("evidence")
    final = state(db.factory, "evidence")
    assert down["left"] == 0, "the evidence outage was never reached; the test proves nothing"
    assert final.status == "succeeded", (final.error, final.events)
    assert_never_failed(final)
    assert not [e for e in final.events if e[0] == WAIT_EVENT], final.events
    assert completed_per_stage(final) == {stage: 1 for stage in CALL_STAGES}, final.calls
    assert len(final.calls) == 3
    # The unreadable source is disclosed as a gap of its question, never as
    # "no literature exists".
    gaps = final.result["evidence_gaps"]
    assert [(g["source"], g["reason"]) for g in gaps] == [("pubmed", "source_unavailable")], gaps
    assert "EXTERNAL_EVIDENCE_GAP" in [f["code"] for f in final.result["findings"]]


@pytest.mark.parametrize("expired", [False, True])
async def test_orphan_recovery_obeys_original_submission_deadline(monkeypatch, tmp_path, expired):
    """A stale lease can resume only while its submission deadline remains."""
    from app.features.plan_generation.jobs import recovery
    from app.features.plan_generation.jobs.identity import HEARTBEAT_STALE_SECONDS
    from app.models.plan_generation_job import PlanGenerationJob

    db = worker_db(monkeypatch, tmp_path)
    now = datetime.now(timezone.utc)
    age_seconds = 300 if expired else HEARTBEAT_STALE_SECONDS + 30
    created_at = now - timedelta(seconds=age_seconds)
    original_deadline = created_at + timedelta(seconds=240)
    assert HEARTBEAT_STALE_SECONDS + 30 < 240
    with db.factory() as s:
        s.add(
            PlanGenerationJob(
                id="orphan",
                doctor_id=1,
                clinic_id=1,
                status="running",
                progress_step="author_grounded_rehabilitation_plan",
                request_payload=payload(),
                request_hash="orphan",
                worker_id="host:1:dead",
                heartbeat_at=now - timedelta(seconds=HEARTBEAT_STALE_SECONDS + 10),
                attempt_count=recovery.MAX_ATTEMPTS,
                created_at=created_at,
                generation_deadline_at=original_deadline,
            )
        )
        s.commit()
    with db.factory() as s:
        result = recovery.recover_orphaned_jobs(s, schedule=lambda *a: None, statuses=("running",))
    snapshot = state(db.factory, "orphan")
    assert snapshot.deadline == original_deadline
    if expired:
        assert result.failed == ["orphan"] and not result.waiting, result
        assert (snapshot.status, snapshot.error) == ("failed", "GENERATION_DEADLINE_EXPIRED")
        assert not [e for e in snapshot.events if e[0] == WAIT_EVENT]
        return
    assert result.waiting == ["orphan"] and not result.failed, result
    assert_never_failed(snapshot)
    assert (snapshot.status, snapshot.step) == ("queued", WAIT_STEP)
    assert [e for e in snapshot.events if e[0] == WAIT_EVENT][-1][2]["code"] == "PROCESS_RESTART"
