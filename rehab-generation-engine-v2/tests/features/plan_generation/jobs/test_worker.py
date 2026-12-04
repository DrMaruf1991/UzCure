"""Worker tests (Steps 102–107).

Covers the 4 paths through `_run_job`:
  - happy: mark_running → progress → mark_succeeded
  - domain error: mark_running → mark_failed(error.code)
  - timeout: mark_running → mark_failed(JOB_TIMEOUT)
  - unexpected: mark_running → mark_failed(UNEXPECTED_ERROR)
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import threading
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application.ports import GenerationOutcome
from app.features.plan_generation.domain import (
    Actions,
    DietPlan,
    DrugInteraction,
    Exercise,
    GeneratedPlan,
    LLMUpstreamError,
    PatientNotFound,
    ClinicalContextNeedsInput,
    Phase,
    PlanMetadata,
)
from app.features.plan_generation.jobs import worker as worker_module


@pytest.fixture
def fake_job_repo():
    class _Repo:
        def __init__(self):
            self.calls = []

        async def mark_running(self, *, job_id, step=None, worker_id=None):
            # Returns True: this fake models WINNING the claim. The real repo
            # returns the UPDATE ... WHERE status='queued' rowcount, and _run_job
            # aborts on False so a lost claim never bills a second generation.
            self.calls.append(("mark_running", job_id, step))
            return True

        async def heartbeat(self, *, job_id, worker_id=None):
            self.calls.append(("heartbeat", job_id))
            return True

        async def update_progress(self, *, job_id, step) -> bool:
            # Returns whether the row is STILL `running`. The worker stops at a
            # stage boundary on an explicit False, which is what makes a
            # doctor's cancel actually halt the generation rather than only
            # fencing its terminal write.
            self.calls.append(("update_progress", job_id, step))
            return True

        async def mark_succeeded(self, *, job_id, result, evidence_ledger=None):
            self.calls.append(("mark_succeeded", job_id, result))
            return True  # this worker won the fence (audit H2 contract)

        async def mark_failed(self, *, job_id, code, message, detail=None, failure_trace=None):
            # `detail` carries the flattened exception chain so a failed
            # generation is diagnosable from the API; the fake must accept it.
            self.calls.append(("mark_failed", job_id, code, message))

        async def fail_unclaimed(self, *, job_id, code, message, detail=None):
            self.calls.append(("fail_unclaimed", job_id, code, message))
            return True

        async def mark_needs_clinician_input(self, *, job_id, assessment, self_report=None):
            self.calls.append(("mark_needs_clinician_input", job_id, assessment, self_report))

        async def record_usage(self, *, job_id, totals):
            self.calls.append(("record_usage", job_id, totals))

        async def wait_for_ai_service(self, *, job_id, code):
            # NEVER-FAIL-TRANSIENT: a transient cause returns the job to the
            # queue, waiting for the AI service, instead of failing it.
            self.calls.append(("wait_for_ai_service", job_id, code))
            return True

    return _Repo()


def _good_plan() -> GeneratedPlan:
    return GeneratedPlan(
        plan_metadata=PlanMetadata(
            patient_name="X",
            patient_id="0",
            diagnosis_short="t",
            start_date="2026-05-05",
            total_duration_weeks=1,
            total_duration_days=7,
            reward_day="Mon",
            post_discharge_cap_weeks=1,
            post_discharge_note="x",
        ),
        phases=[
            Phase(
                phase_number=1,
                phase_name="x",
                duration="1w",
                goal="g",
                exercises=[Exercise(name="A")],
            )
        ],
        diet_plan=DietPlan(),
        actions=Actions(approve_button="A", edit_button="E", reject_button="R"),
    )


def _good_outcome() -> GenerationOutcome:
    return GenerationOutcome(
        plan=_good_plan(),
        llm_input_tokens=100,
        llm_output_tokens=200,
        llm_cache_read_tokens=0,
        llm_latency_ms=42,
        estimated_cost_usd=0.05,
        ai_suggested_exercise_count=0,
    )


def _patch_session(monkeypatch):
    """Stub SessionLocal so worker doesn't open real DB."""

    class _DB:
        def close(self):
            pass

        def rollback(self):
            pass

    async def _no_prior_calls(db, job_id, attempt_no=None):
        return 0

    monkeypatch.setattr(worker_module, "SessionLocal", lambda: _DB())
    # This unit seam supplies the immutable accepted-row timestamp; SQL deadline
    # reads and expiry are exercised by test_submission_deadline.
    accepted_deadline = datetime.now(timezone.utc) + timedelta(seconds=240)
    monkeypatch.setattr(worker_module, "_submission_deadline", lambda _job: accepted_deadline)
    # The stub session cannot answer the record-name read (SILENT-5 pins it).
    monkeypatch.setattr(worker_module, "_patient_known_identifiers", lambda db, patient_id, clinic_id: ())
    # A ledger read this stub cannot answer, and it fails closed (review M1).
    monkeypatch.setattr(worker_module, "_prior_physical_calls", _no_prior_calls)
    async def no_presentation_usage(_db, _job):
        return {}
    monkeypatch.setattr(worker_module, "_prior_presentation_usage", no_presentation_usage)
    monkeypatch.setattr(worker_module, "_attempt_call_floor", _no_prior_calls)



def _patch_repo(monkeypatch, fake):
    monkeypatch.setattr(worker_module, "SqlJobRepo", lambda db: fake)


def _patch_generation(monkeypatch, use_case):
    """P1-T13: the generation seam is the three-call pipeline's entry."""
    from app.features.plan_generation.application import candidate_runner
    from tests.features.plan_generation.jobs.scripted_source_context import patch_scripted_source_context

    patch_scripted_source_context(monkeypatch)

    monkeypatch.setattr(
        candidate_runner,
        "run_candidate_generation",
        lambda **kw: use_case.execute(
            None, job_id=kw["subject"]["job_id"], report_progress=kw.get("report_progress")
        ),
    )
    monkeypatch.setattr(
        worker_module, "_candidate_policy", lambda: SimpleNamespace(policy_hash=lambda: "0" * 64)
    )


@pytest.mark.asyncio
async def test_heartbeat_owns_an_isolated_database_session(monkeypatch):
    """The liveness writer must never share the job state-machine Session.

    A live generation reproduced the failure this guards: the provider returned
    a valid clinical-context assessment, but the concurrent heartbeat and
    terminal-state write used the same sync SQLAlchemy Session from two executor
    threads.  The terminal UPDATE was never emitted and the row stayed running.
    """

    events: list[object] = []

    class _HeartbeatDB:
        def close(self):
            events.append("closed")

    class _HeartbeatRepo:
        def __init__(self, db):
            events.append(("repo", db))

        async def heartbeat(self, *, job_id, worker_id=None):
            events.append(("heartbeat", job_id))
            return False

    monkeypatch.setattr(worker_module, "HEARTBEAT_INTERVAL_SECONDS", 0)
    monkeypatch.setattr(worker_module, "SessionLocal", _HeartbeatDB)
    monkeypatch.setattr(worker_module, "SqlJobRepo", _HeartbeatRepo)

    await worker_module._heartbeat_loop("job-isolated")

    assert events[0][0] == "repo"
    assert events[1] == ("heartbeat", "job-isolated")
    assert events[2] == "closed"


# ──────────────────────────────────────────────────────────────────────────
# Happy path
# ──────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_happy_path_marks_succeeded(monkeypatch, fake_job_repo):
    _patch_session(monkeypatch)
    _patch_repo(monkeypatch, fake_job_repo)

    class _UC:
        async def execute(self, cmd, *, job_id, report_progress=None):
            if report_progress:
                await report_progress("assess_patient_context")
                await report_progress("author_grounded_rehabilitation_plan")
            return _good_outcome()

    _patch_generation(monkeypatch, _UC())
    monkeypatch.setattr(worker_module, "SqlExerciseRepo", lambda db, *, permission_use=None: object())
    monkeypatch.setattr(worker_module, "build_llm_provider", lambda: object())

    await worker_module._run_job(
        job_id="job-1",
        payload={
            "doctor_id": 1,
            "clinic_id": 1,
            "case_history_text": "x" * 30,
            "output_language": "uz",
        },
    )

    actions = [c[0] for c in fake_job_repo.calls]
    assert "mark_running" in actions
    assert "update_progress" in actions
    assert "mark_succeeded" in actions
    success_call = next(c for c in fake_job_repo.calls if c[0] == "mark_succeeded")
    result = success_call[2]
    assert "__meta" in result
    assert result["__meta"]["input_tokens"] == 100


# ──────────────────────────────────────────────────────────────────────────
# Domain error → mark_failed with error.code
# ──────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("blocking_dependency", ["resolve_timeout_budget", "build_llm_provider"])
async def test_provider_db_wait_does_not_block_connection_release(
    monkeypatch, fake_job_repo, blocking_dependency
):
    """A contended provider lookup must allow other loop tasks to release DB work."""
    _patch_session(monkeypatch)
    _patch_repo(monkeypatch, fake_job_repo)
    released = threading.Event()
    observed = []
    budget = ("gpt-5.5", (300, 90, 90), "actual_model")

    def lookup():
        # Represents a pool checkout waiting for a request/heartbeat to finish.
        asyncio_loop.call_soon_threadsafe(lambda: asyncio_loop.call_later(0.02, released.set))
        observed.append(released.wait(timeout=0.3))
        return budget if blocking_dependency == "resolve_timeout_budget" else object()

    class UseCase:
        async def execute(self, cmd, *, job_id, report_progress=None):
            return _good_outcome()

    asyncio_loop = asyncio.get_running_loop()
    _patch_generation(monkeypatch, UseCase())
    monkeypatch.setattr(worker_module, "SqlExerciseRepo", lambda db, *, permission_use=None: object())
    monkeypatch.setattr(worker_module, "resolve_timeout_budget", lambda: budget)
    monkeypatch.setattr(worker_module, "build_llm_provider", lambda: object())
    monkeypatch.setattr(worker_module, blocking_dependency, lookup)
    await worker_module._run_job(
        job_id="job-provider-pool-wait",
        payload={
            "doctor_id": 1,
            "clinic_id": 1,
            "case_history_text": "x" * 30,
            "output_language": "en",
        },
    )
    assert observed and all(observed), "provider DB lookup stalled the asyncio event loop"
    assert any(call[0] == "mark_succeeded" for call in fake_job_repo.calls)


@pytest.mark.asyncio
async def test_domain_error_marks_failed_with_code(monkeypatch, fake_job_repo):
    _patch_session(monkeypatch)
    _patch_repo(monkeypatch, fake_job_repo)

    class _UC:
        async def execute(self, cmd, *, job_id, report_progress=None):
            raise PatientNotFound("missing patient 99")

    _patch_generation(monkeypatch, _UC())
    monkeypatch.setattr(worker_module, "SqlExerciseRepo", lambda db, *, permission_use=None: object())
    monkeypatch.setattr(worker_module, "build_llm_provider", lambda: object())

    await worker_module._run_job(
        job_id="job-2",
        payload={
            "doctor_id": 1,
            "clinic_id": 1,
            "patient_id": 99,
            "case_history_text": "x" * 30,
            "output_language": "uz",
        },
    )

    failed = next(c for c in fake_job_repo.calls if c[0] == "mark_failed")
    assert failed[2] == "PATIENT_NOT_FOUND"
    assert "missing patient 99" in failed[3]


@pytest.mark.asyncio
async def test_unusable_clinical_context_is_persisted_as_needs_input_not_failure(
    monkeypatch, fake_job_repo
):
    _patch_session(monkeypatch)
    _patch_repo(monkeypatch, fake_job_repo)
    assessment = {
        "artifact_type": "clinical_context_assessment",
        "generation_context_usable": False,
        "planning_timeframe": "unclear",
        "required_clinician_inputs": ["Confirm current blood pressure"],
    }

    class _UC:
        async def execute(self, cmd, *, job_id, report_progress=None):
            worker_module.spend_ledger.record(
                SimpleNamespace(
                    input_tokens=2852,
                    output_tokens=9142,
                    cache_read_tokens=0,
                    estimated_cost_usd=0.115408,
                    latency_ms=150742,
                    model="gpt-5.6-terra",
                )
            )
            raise ClinicalContextNeedsInput(assessment)

    _patch_generation(monkeypatch, _UC())
    monkeypatch.setattr(worker_module, "SqlExerciseRepo", lambda db, *, permission_use=None: object())
    monkeypatch.setattr(worker_module, "build_llm_provider", lambda: object())

    await worker_module._run_job(
        job_id="job-context-input",
        payload={
            "doctor_id": 1,
            "clinic_id": 1,
            "patient_id": 99,
            "case_history_text": "x" * 30,
            "output_language": "uz",
        },
    )

    assert not any(c[0] == "mark_failed" for c in fake_job_repo.calls)
    persisted = next(c for c in fake_job_repo.calls if c[0] == "mark_needs_clinician_input")
    assert persisted[2] == assessment
    usage = next(c for c in fake_job_repo.calls if c[0] == "record_usage")
    assert usage[1] == "job-context-input"
    assert usage[2]["input_tokens"] == 2852
    assert usage[2]["output_tokens"] == 9142
    assert usage[2]["estimated_cost_usd"] == 0.115408
    assert usage[2]["model_route"] == "gpt-5.6-terra"


# ──────────────────────────────────────────────────────────────────────────
# Timeout
# ──────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_submission_expiry_is_terminal_without_renewal(monkeypatch, fake_job_repo):
    _patch_session(monkeypatch)
    _patch_repo(monkeypatch, fake_job_repo)

    class _SlowUC:
        async def execute(self, cmd, *, job_id, report_progress=None):
            await asyncio.sleep(10)  # blocks past the override timeout

    _patch_generation(monkeypatch, _SlowUC())
    monkeypatch.setattr(worker_module, "SqlExerciseRepo", lambda db, *, permission_use=None: object())
    monkeypatch.setattr(worker_module, "build_llm_provider", lambda: object())

    expiry = datetime.now(timezone.utc) + timedelta(milliseconds=50)
    expired = []
    monkeypatch.setattr(worker_module, "_submission_deadline", lambda _job: expiry)
    monkeypatch.setattr(worker_module, "_expire_submission", expired.append)

    await worker_module._run_job(
        job_id="job-3",
        payload={
            "doctor_id": 1,
            "clinic_id": 1,
            "case_history_text": "x" * 30,
            "output_language": "uz",
        },
    )

    assert expired == ["job-3"]
    assert not [c for c in fake_job_repo.calls if c[0] in {"mark_succeeded", "wait_for_ai_service"}]



# ──────────────────────────────────────────────────────────────────────────
# Unexpected error
# ──────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_unexpected_error_marks_unexpected(monkeypatch, fake_job_repo):
    _patch_session(monkeypatch)
    _patch_repo(monkeypatch, fake_job_repo)

    class _BoomUC:
        async def execute(self, cmd, *, job_id, report_progress=None):
            raise RuntimeError("library crashed")

    _patch_generation(monkeypatch, _BoomUC())
    monkeypatch.setattr(worker_module, "SqlExerciseRepo", lambda db, *, permission_use=None: object())
    monkeypatch.setattr(worker_module, "build_llm_provider", lambda: object())

    await worker_module._run_job(
        job_id="job-4",
        payload={
            "doctor_id": 1,
            "clinic_id": 1,
            "case_history_text": "x" * 30,
            "output_language": "uz",
        },
    )

    # NEVER-FAIL d28: an unexpected error waits (queued, waiting) with an
    # operator alert from the sixth consecutive wait; it is never failed.
    waited = next(c for c in fake_job_repo.calls if c[0] == "wait_for_ai_service")
    assert waited[2] == "UNEXPECTED_ERROR"
    assert not [c for c in fake_job_repo.calls if c[0] == "mark_failed"]


# ──────────────────────────────────────────────────────────────────────────
# Result shape
# ──────────────────────────────────────────────────────────────────────────


def test_outcome_to_result_strips_internal_fields():
    plan = _good_plan()
    plan.phases[0].exercises[0].exercise_id = "INTERNAL_X"
    plan.phases[0].exercises[0].ai_suggested = True

    outcome = GenerationOutcome(
        plan=plan,
        llm_input_tokens=10,
        llm_output_tokens=20,
        llm_cache_read_tokens=0,
        llm_latency_ms=1,
        estimated_cost_usd=0.001,
        ai_suggested_exercise_count=1,
    )
    result = worker_module._outcome_to_result(outcome)
    ex = result["phases"][0]["exercises"][0]
    assert "exercise_id" not in ex  # stripped from the PUBLIC phases
    assert "ai_suggested" not in ex
    assert result["__meta"]["ai_suggested_exercise_count"] == 1
    # SAF-C: no interaction tier is advertised (the deterministic tier had no producer).
    assert "deterministic_drug_interactions" not in result["__meta"]
    assert result["__meta"]["drug_interactions"] == 0

    # ...but provenance SURVIVES in __meta so the plan writer can persist the real
    # registry exercise_id (previously lost -> every plan_exercise stored "").
    prov = result["__meta"]["exercise_provenance"]
    assert prov, "exercise_provenance must be carried for the writer"
    p0 = prov[0]
    assert p0["exercise_id"] == "INTERNAL_X"
    assert p0["origin"] == "registry"
    assert p0["phase_number"] == plan.phases[0].phase_number and p0["index"] == 0


# ──────────────────────────────────────────────────────────────────────────
# Per-job DB session contract (Step 103) — close called even on failure
# ──────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_db_session_closed_on_success(monkeypatch, fake_job_repo):
    _patch_session(monkeypatch)
    closed = {"v": False}

    class _DB:
        def close(self):
            closed["v"] = True

    monkeypatch.setattr(worker_module, "SessionLocal", lambda: _DB())
    _patch_repo(monkeypatch, fake_job_repo)

    class _UC:
        async def execute(self, cmd, *, job_id, report_progress=None):
            return _good_outcome()

    _patch_generation(monkeypatch, _UC())
    monkeypatch.setattr(worker_module, "SqlExerciseRepo", lambda db, *, permission_use=None: object())
    monkeypatch.setattr(worker_module, "build_llm_provider", lambda: object())

    await worker_module._run_job(
        job_id="job-5",
        payload={
            "doctor_id": 1,
            "clinic_id": 1,
            "case_history_text": "x" * 30,
            "output_language": "uz",
        },
    )
    assert closed["v"] is True


@pytest.mark.asyncio
async def test_db_session_closed_on_error(monkeypatch, fake_job_repo):
    _patch_session(monkeypatch)
    closed = {"v": False}

    class _DB:
        def close(self):
            closed["v"] = True

    monkeypatch.setattr(worker_module, "SessionLocal", lambda: _DB())
    _patch_repo(monkeypatch, fake_job_repo)

    class _BoomUC:
        async def execute(self, cmd, *, job_id, report_progress=None):
            raise LLMUpstreamError("boom")

    _patch_generation(monkeypatch, _BoomUC())
    monkeypatch.setattr(worker_module, "SqlExerciseRepo", lambda db, *, permission_use=None: object())
    monkeypatch.setattr(worker_module, "build_llm_provider", lambda: object())

    await worker_module._run_job(
        job_id="job-6",
        payload={
            "doctor_id": 1,
            "clinic_id": 1,
            "case_history_text": "x" * 30,
            "output_language": "uz",
        },
    )
    assert closed["v"] is True


# ──────────────────────────────────────────────────────────────────────────
# Orphan guard: a failure BEFORE the use case runs (settings load / payload
# validation) must transition the job, never leave it stuck in `queued` with a
# dead task. Settings wait for the operator (NEVER-FAIL e12); an unreadable
# payload stays a stop (d29).
# Root cause frozen: `get_plan_v2_settings()` used to run OUTSIDE the try, so a
# PlanV2Settings ValidationError killed the asyncio task with the job still
# `queued` and no error surfaced to the doctor (reproduced in production: job
# hung on "queued" after a bad PLAN_V2_* env → "Task exception was never
# retrieved"). The load now runs inside the try/except.
# ──────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_settings_load_failure_marks_failed_not_orphaned(monkeypatch, fake_job_repo):
    _patch_session(monkeypatch)
    _patch_repo(monkeypatch, fake_job_repo)

    def _boom_settings():
        raise ValueError("PLAN_V2_OUTCOME_TIMEOUT_SECONDS must be >= 2 * provider")

    monkeypatch.setattr(worker_module, "get_plan_v2_settings", _boom_settings)

    # Must NOT raise out of _run_job (that is exactly the orphan bug).
    await worker_module._run_job(
        job_id="job-orphan",
        payload={
            "doctor_id": 1,
            "clinic_id": 1,
            "case_history_text": "x" * 30,
            "output_language": "uz",
        },
    )

    actions = [c[0] for c in fake_job_repo.calls]
    assert "mark_running" in actions
    # NEVER-FAIL e12: the job is not orphaned and not failed either. It is
    # handed back to the queue, waiting, with an operator alert (the cause is
    # the operator's), so it resumes once the settings load.
    assert "wait_for_ai_service" in actions, (
        "a settings-load failure must transition the job, not orphan it in queued"
    )
    assert "mark_failed" not in actions
    waited = next(c for c in fake_job_repo.calls if c[0] == "wait_for_ai_service")
    assert waited[2] == "SETTINGS_UNAVAILABLE"


@pytest.mark.asyncio
async def test_bad_payload_is_held_not_orphaned(monkeypatch, fake_job_repo):
    _patch_session(monkeypatch)
    _patch_repo(monkeypatch, fake_job_repo)
    held: list[tuple[str, str]] = []

    async def hold(job_id, exc, *, cause, **fields):
        held.append((job_id, cause))

    monkeypatch.setattr(worker_module, "_hold_for_operator", hold)

    # A payload that fails GeneratePlanCommand validation (missing required fields)
    # is not orphaned -- and, since the request is read before the claim (ledger
    # OM-13), consumes no claim. NEVER-FAIL d29: it is held for the operator,
    # never failed (tests/features/plan_generation/jobs/
    # test_the_worker_never_fails_a_generation.py drives the real hold).
    await worker_module._run_job(job_id="job-badpayload", payload={"nonsense": True})

    actions = [c[0] for c in fake_job_repo.calls]
    assert "mark_running" not in actions
    assert "fail_unclaimed" not in actions and "mark_failed" not in actions
    assert held == [("job-badpayload", "JOB_PAYLOAD_UNREADABLE")]


# ──────────────────────────────────────────────────────────────────────────
# Mandatory evidence-ledger gate
# ──────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_ledger_write_failure_fails_closed_for_patient_plan(monkeypatch, fake_job_repo):
    """A patient-linked plan whose evidence-ledger row cannot be committed is
    never marked succeeded with no durable audit trail (EVIDENCE_LEDGER_WRITE_FAILED);
    the job waits and resumes instead of failing (NEVER-FAIL-TRANSIENT c9)."""
    _patch_session(monkeypatch)
    _patch_repo(monkeypatch, fake_job_repo)
    from app.features.plan_generation.infrastructure import patient_identity

    def bind_identity(db, plan, *, patient_id, clinic_id):
        assert (patient_id, clinic_id) == (42, 1)
        plan.plan_metadata.patient_id = "42"
        plan.plan_metadata.patient_name = "Synthetic ledger test patient"

    monkeypatch.setattr(patient_identity, "bind_plan_patient_identity", bind_identity)

    class _UC:
        async def execute(self, cmd, *, job_id, report_progress=None):
            return _good_outcome()

    _patch_generation(monkeypatch, _UC())
    monkeypatch.setattr(worker_module, "SqlExerciseRepo", lambda db, *, permission_use=None: object())
    monkeypatch.setattr(worker_module, "build_llm_provider", lambda: object())

    def _boom(*, cmd, outcome, review=None):
        assert outcome.plan.plan_metadata.patient_id == "42"
        assert outcome.plan.plan_metadata.patient_name == "Synthetic ledger test patient"
        raise RuntimeError("db down")

    monkeypatch.setattr(worker_module, "build_ledger_entry", _boom)

    await worker_module._run_job(
        job_id="job-ledger-fail",
        payload={
            "doctor_id": 1,
            "clinic_id": 1,
            "patient_id": 42,
            "case_history_text": "x" * 30,
            "output_language": "uz",
        },
    )

    actions = [c[0] for c in fake_job_repo.calls]
    assert "mark_succeeded" not in actions, "must NOT succeed without a durable ledger row"
    # Still fail closed on delivery, but not failed (NEVER-FAIL-TRANSIENT c9):
    # the job waits and the next attempt replays the paid calls and writes the
    # ledger row again, buying nothing.
    waited = next(c for c in fake_job_repo.calls if c[0] == "wait_for_ai_service")
    assert waited[2] == "EVIDENCE_LEDGER_WRITE_FAILED"
    assert "mark_failed" not in actions


@pytest.mark.asyncio
async def test_patientless_run_skips_ledger_and_succeeds(monkeypatch, fake_job_repo):
    """The case-history-only flow (no patient_id) legitimately skips the ledger
    (no patient FK target) and still succeeds — the gate must not over-fail it."""
    _patch_session(monkeypatch)
    _patch_repo(monkeypatch, fake_job_repo)

    class _UC:
        async def execute(self, cmd, *, job_id, report_progress=None):
            return _good_outcome()

    _patch_generation(monkeypatch, _UC())
    monkeypatch.setattr(worker_module, "SqlExerciseRepo", lambda db, *, permission_use=None: object())
    monkeypatch.setattr(worker_module, "build_llm_provider", lambda: object())

    called = {"n": 0}

    def _skip(*, cmd, outcome, review=None):
        called["n"] += 1
        return None  # patient-less: writer returns None

    monkeypatch.setattr(worker_module, "build_ledger_entry", _skip)

    await worker_module._run_job(
        job_id="job-no-patient",
        payload={
            "doctor_id": 1,
            "clinic_id": 1,
            "case_history_text": "x" * 30,
            "output_language": "uz",
        },
    )

    actions = [c[0] for c in fake_job_repo.calls]
    assert "mark_succeeded" in actions
    assert "mark_failed" not in actions


def test_write_ledger_entry_records_grounding_evidence(monkeypatch):
    """The ledger row must durably record the external evidence (PMIDs) that
    grounded the plan — previously it captured none."""
    from app.features.plan_generation.infrastructure import ledger_writer
    from app.features.plan_generation.domain import GeneratePlanCommand

    plan = _good_plan()
    plan.phases[0].exercises[0].exercise_id = "NEURO_UL_REACH_001"
    plan.phases[0].exercises[0].evidence_pmids = ["11111111", "22222222"]

    outcome = GenerationOutcome(
        plan=plan,
        llm_input_tokens=1,
        llm_output_tokens=1,
        llm_cache_read_tokens=0,
        llm_latency_ms=1,
        estimated_cost_usd=0.0,
        ai_suggested_exercise_count=0,
        llm_model="claude-opus-4-8",
    )
    cmd = GeneratePlanCommand.model_validate(
        {
            "doctor_id": 1,
            "clinic_id": 1,
            "patient_id": 7,
            "case_history_text": "x" * 30,
            "output_language": "uz",
        }
    )

    captured = {}

    class _DB:
        def add(self, obj):
            captured["entry"] = obj

        def commit(self):
            pass

    ledger_writer.write_ledger_entry(_DB(), cmd=cmd, outcome=outcome)
    entry = captured["entry"]
    pq = entry.pubmed_queries
    assert pq["unique_pmid_count"] == 2
    assert set(pq["unique_pmids"]) == {"11111111", "22222222"}
    assert pq["grounding_evidence"][0]["ref"] == "NEURO_UL_REACH_001"
    assert pq["grounding_evidence"][0]["pmids"] == ["11111111", "22222222"]


def _plan_with_drug_interactions() -> GeneratedPlan:
    """A plan that CARRIES drug interactions.

    Every other fixture in this file builds a plan with an empty
    ``drug_interactions`` list. That means ``plan_dis`` in the ledger writer is
    always empty, the per-interaction comprehension never executes, and every
    attribute it reads is dead code as far as the test suite is concerned.

    That gap is not hypothetical. Removing ``DrugInteraction.source`` once
    passed 665 local tests and a fully green CI, then broke production for ~70
    minutes: ``ledger_writer`` still read ``di.source``, so every generation for
    a patient on medication raised, and the mandatory evidence-ledger gate
    failed the job closed. A patient taking medication is the most ordinary
    clinical input there is — it must not be the uncovered path.
    """
    plan = _good_plan()
    plan.drug_interactions = [
        DrugInteraction(
            title="Warfarin + ibuprofen - major bleeding risk",
            description="NSAIDs potentiate warfarin and independently impair platelets.",
            severity="Block",
        ),
        DrugInteraction(
            title="Warfarin + exercise and fall risk",
            description="Supratherapeutic INR with recent falls raises bleeding risk.",
            severity="Caution",
        ),
        DrugInteraction(
            title="Paracetamol - no interaction",
            description="Safe first-line analgesic here.",
            severity="OK",
        ),
    ]
    return plan


def test_write_ledger_entry_with_drug_interactions_regression():
    """REGRESSION (production incident, ~70 min): the ledger writer must survive
    and correctly record a plan that carries drug interactions.

    This exercises the per-interaction loop in ``write_ledger_entry`` that no
    other test reaches. If a field the writer reads off ``DrugInteraction`` is
    removed or renamed, this test raises where the old suite stayed green.
    """
    from app.features.plan_generation.infrastructure import ledger_writer
    from app.features.plan_generation.domain import GeneratePlanCommand

    outcome = GenerationOutcome(
        plan=_plan_with_drug_interactions(),
        llm_input_tokens=1,
        llm_output_tokens=1,
        llm_cache_read_tokens=0,
        llm_latency_ms=1,
        estimated_cost_usd=0.0,
        ai_suggested_exercise_count=0,
        llm_model="claude-opus-4-8",
    )
    cmd = GeneratePlanCommand.model_validate(
        {
            "doctor_id": 1,
            "clinic_id": 1,
            "patient_id": 7,
            "case_history_text": "x" * 30,
            "output_language": "en",
        }
    )

    captured = {}

    class _DB:
        def add(self, obj):
            captured["entry"] = obj

        def commit(self):
            pass

    # The call itself is the regression assertion: the incident manifested as an
    # exception here, before any field could be inspected.
    plan_id = ledger_writer.write_ledger_entry(_DB(), cmd=cmd, outcome=outcome)
    assert plan_id is not None

    entry = captured["entry"]

    # Every interaction must reach the audit row — the ledger is the durable
    # record of what drug-safety signal the doctor was shown.
    recorded = entry.drug_verification["drug_interactions"]
    assert len(recorded) == 3
    titles = {d["title"] for d in recorded}
    assert "Warfarin + ibuprofen - major bleeding risk" in titles

    # Only actionable severities become fired safety rules; "OK" must not.
    fired = entry.safety_rules_fired
    assert any(r.startswith("DRUG:") and r.endswith(":Block") for r in fired)
    assert any(r.startswith("DRUG:") and r.endswith(":Caution") for r in fired)
    assert not any(r.endswith(":OK") for r in fired), (
        "an 'OK' interaction is not a fired safety rule and must not be recorded as one"
    )


def test_write_ledger_entry_with_no_drug_interactions_still_works():
    """The empty case must keep working — this is the path every other test in
    this file exercises, kept explicit so the regression above cannot be
    'fixed' by making the writer require interactions."""
    from app.features.plan_generation.infrastructure import ledger_writer
    from app.features.plan_generation.domain import GeneratePlanCommand

    outcome = GenerationOutcome(
        plan=_good_plan(),
        llm_input_tokens=1,
        llm_output_tokens=1,
        llm_cache_read_tokens=0,
        llm_latency_ms=1,
        estimated_cost_usd=0.0,
        ai_suggested_exercise_count=0,
        llm_model="claude-opus-4-8",
    )
    cmd = GeneratePlanCommand.model_validate(
        {
            "doctor_id": 1,
            "clinic_id": 1,
            "patient_id": 7,
            "case_history_text": "x" * 30,
            "output_language": "en",
        }
    )

    captured = {}

    class _DB:
        def add(self, obj):
            captured["entry"] = obj

        def commit(self):
            pass

    assert ledger_writer.write_ledger_entry(_DB(), cmd=cmd, outcome=outcome) is not None
    assert captured["entry"].drug_verification["drug_interactions"] == []
    assert not any(r.startswith("DRUG:") for r in captured["entry"].safety_rules_fired)
