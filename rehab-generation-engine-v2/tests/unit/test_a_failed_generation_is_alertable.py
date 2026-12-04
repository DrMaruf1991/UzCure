"""A failed clinical generation must produce a signal an operator can watch.

MEASURED on the production Application Insights workspace, 12 hours of live
traffic during which generations were observed failing with
PROVIDER_RATE_LIMIT, PROVIDER_TIMEOUT, CLAIM_EVIDENCE_BLOCKED,
UNEXPECTED_ERROR and SAFETY_INTERPRETATION_BLOCKED:

    INFO      22,485
    WARNING       14
    ERROR          0
    exceptions     0   (24h)

Every terminal failure was logged at INFO or WARNING, and nothing was recorded
on the span. So an Azure alert rule on `exceptions`, or on ERROR severity, could
never fire, and the evidence sat buried in twenty-two thousand INFO traces.
Nobody would learn that a clinic's generations were failing except by a doctor
complaining.

This changes no control flow and nothing the doctor sees. It emits the one
signal an operator can act on, at all three terminal-failure sites: the domain
error branch, the job timeout, and the generic handler.

HOW THIS IS PROVEN. Earlier revisions counted the string
`"_record_terminal_failure("` in the worker's source and asserted
`"logger.error(" in src`. Both pass on a call site that is unreachable, on a
call that is commented out in a way the count still matches, and on a
`logger.error` that never executes. Every test below RUNS the code: the three
terminal branches are driven through the real `_run_job_inner`, and the assertion
is on the log records actually emitted and the exception actually recorded on
the span -- the two surfaces an operator's alert rule reads.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import logging
import sys
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import OperationalError

from app.db.database import SessionLocal, engine
from app.features.plan_generation.domain import DomainError
from app.features.plan_generation.domain.errors import LLMTimeoutError
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.features.plan_generation.jobs import worker
from app.features.plan_generation.jobs.identity import get_worker_id
from app.models.ai_audit_log import AIAuditLog
from app.models.llm_usage_log import LLMUsageLog
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from tests._reference_rows import seed
from tests.fixture_schema import create_tables

_MARKER = "plan_generation_terminal_failure"


# ── The alert surfaces ─────────────────────────────────────────────────────


class _RecordingSpan:
    """Stands in for a live OTel span, which is what feeds the `exceptions`
    table an Azure alert rule can be written against."""

    def __init__(self, recording: bool = True):
        self._recording = recording
        self.exceptions: list[BaseException] = []
        self.attributes: dict[str, object] = {}

    def is_recording(self) -> bool:
        return self._recording

    def record_exception(self, exc: BaseException) -> None:
        self.exceptions.append(exc)

    def set_attribute(self, key: str, value: object) -> None:
        self.attributes[key] = value


@pytest.fixture
def span(monkeypatch) -> _RecordingSpan:
    from opentelemetry import trace as otel_trace

    recorder = _RecordingSpan()
    monkeypatch.setattr(otel_trace, "get_current_span", lambda *a, **k: recorder)
    return recorder


def _alertable(caplog) -> list[logging.LogRecord]:
    """The records an operator's alert rule would actually match: ERROR
    severity, carrying the terminal-failure marker."""
    return [r for r in caplog.records if r.levelno >= logging.ERROR and _MARKER in r.getMessage()]


# ── Driving the real worker through each terminal branch ───────────────────


class _StubJobRepo:
    """The queue row. Only the calls the failure paths make are implemented."""

    def __init__(self, db=None):
        self.failed: list[tuple[str, str]] = []
        self.needs_input = 0

    async def mark_running(self, **kw):
        return True

    async def update_progress(self, **kw):
        return True

    async def mark_failed(self, *, job_id, code, message, detail=None, failure_trace=None):
        self.failed.append((code, message))

    async def mark_needs_clinician_input(self, **kw):
        self.needs_input += 1

    async def record_usage(self, **kw):
        return None


class _NoCloseSession:
    """`_run_job_inner` owns its session and closes it in `finally`."""

    def __init__(self, session):
        self._session = session

    def __getattr__(self, name):
        return getattr(self._session, name)

    def close(self):  # noqa: D401 - deliberately inert
        return None


@pytest.fixture
def db():
    # The call ledger too: the worker reads the episode's prior calls after the
    # claim, and that read fails closed now (review M1).
    create_tables(
        engine,
        [AIAuditLog.__table__, PlanGenerationCall.__table__, PlanGenerationEvent.__table__, PlanGenerationJob.__table__],
    )
    s = SessionLocal()
    # The clinic, doctor and patient the failing job's audit rows refer to
    # (ai_audit_logs_clinic_id_fkey and its siblings on the migrated schema).
    seed(s, users=[90710], patients=[(90711, 90712)])
    s.query(AIAuditLog).filter(AIAuditLog.patient_id == 90711).delete()
    s.commit()
    try:
        yield s
    finally:
        s.rollback()
        s.query(AIAuditLog).filter(AIAuditLog.patient_id == 90711).delete()
        s.commit()
        s.close()


@pytest.fixture
def run_failing_job(db, monkeypatch):
    """Run the REAL `_run_job_inner` with a generation that raises `exc`.

    Everything stubbed here is a boundary the worker talks to (the queue row,
    the providers, the usage ledger). The code under test -- the three terminal
    `except` branches and `_record_terminal_failure` -- runs for real. P1-T13:
    the seam is the three-call pipeline's entry.
    """
    from app.features.plan_generation.application import candidate_runner

    repo = _StubJobRepo()

    async def _idle_heartbeat(*a, **k):
        while True:
            await asyncio.sleep(3600)

    monkeypatch.setattr(worker, "SessionLocal", lambda: _NoCloseSession(db))
    monkeypatch.setattr(worker, "SqlJobRepo", lambda _db: repo)
    monkeypatch.setattr(worker, "_heartbeat_loop", _idle_heartbeat)
    monkeypatch.setattr(worker, "build_llm_provider", lambda: object())
    monkeypatch.setattr(worker, "build_evidence_retriever", lambda _db, **_kw: object())
    monkeypatch.setattr(worker, "SqlExerciseRepo", lambda _db, **_kw: object())
    monkeypatch.setattr(worker, "_record_failed_usage", lambda *a, **k: None)
    monkeypatch.setattr(worker, "_record_generation_usage", lambda *a, **k: None)
    monkeypatch.setattr(
        worker, "_candidate_policy", lambda: SimpleNamespace(policy_hash=lambda: "0" * 64)
    )

    created_jobs = []

    def _run(exc: BaseException | None, *, job_id: str = "job-under-test", execute=None):
        # The composition now reads the real job's revision before constructing
        # retrieval adapters. Keep that input real so the scripted failure, not
        # a missing-row refusal, reaches the handler under test.
        if db.get(PlanGenerationJob, job_id) is None:
            db.add(PlanGenerationJob(
                id=job_id, doctor_id=90710, patient_id=90711, clinic_id=90712,
                request_payload={}, request_hash=job_id, status="running",
                worker_id=get_worker_id(), attempt_count=1, edit_count=0,
            ))
            db.commit()
            created_jobs.append(job_id)
        async def _raising_generation(**kw):
            if execute is not None:
                return await execute()
            raise exc

        monkeypatch.setattr(candidate_runner, "run_candidate_generation", _raising_generation)
        asyncio.run(
            worker._run_job_inner(
                job_id=job_id,
                payload={
                    "doctor_id": 90710,
                    "patient_id": 90711,
                    "clinic_id": 90712,
                    "case_history_text": "A case history long enough to validate.",
                    "generation_deadline_at": (datetime.now(timezone.utc) + timedelta(seconds=240)).isoformat(),
                },
            )
        )
        return repo

    _run.repo = repo
    yield _run
    db.rollback()
    if created_jobs:
        db.query(PlanGenerationJob).filter(PlanGenerationJob.id.in_(created_jobs)).delete(synchronize_session=False)
        db.commit()


# ── Every terminal failure site, executed ──────────────────────────────────


@pytest.mark.parametrize(
    "exc, expected_code",
    [
        (DomainError("blocked", code="CLAIM_EVIDENCE_BLOCKED"), "CLAIM_EVIDENCE_BLOCKED"),
        (asyncio.TimeoutError(), "JOB_TIMEOUT"),
        (RuntimeError("something nobody predicted"), "UNEXPECTED_ERROR"),
        # A TimeoutError too, but typed: one call's deadline is not the job's
        # watchdog, and the two need different remedies (P2-T6).
        (LLMTimeoutError("authoring exceeded 300 s"), "LLM_TIMEOUT"),
        # A database that stayed unreachable past the outage retry judged
        # nothing about the case: transient, and a retry resumes (P2-T6).
        (
            OperationalError(
                "SELECT 1", {}, Exception("server closed the connection unexpectedly")
            ),
            "DATABASE_UNAVAILABLE",
        ),
    ],
    ids=["domain_error", "job_timeout", "generic_handler", "llm_timeout", "database_unavailable"],
)
def test_every_terminal_failure_site_emits_an_alertable_signal(
    run_failing_job, span, caplog, exc, expected_code
):
    """THE REGRESSION, executed at all three sites.

    Each of the worker's terminal branches is driven through the real
    `_run_job_inner`. A branch that logs at INFO/WARNING, or that reaches
    `mark_failed` without recording anything, produces no matching record here.
    """
    with caplog.at_level(logging.INFO):
        repo = run_failing_job(exc)

    assert repo.failed and repo.failed[0][0] == expected_code, (
        f"the job did not reach the expected terminal branch: {repo.failed}"
    )

    alertable = _alertable(caplog)
    assert alertable, (
        f"a {expected_code} generation produced NO ERROR-severity record; an "
        "Azure alert rule on ERROR severity could never fire"
    )
    assert any(f"code={expected_code}" in r.getMessage() for r in alertable), (
        "an alert has to be able to group by what actually failed; the failure "
        f"code is absent from every alertable record: "
        f"{[r.getMessage() for r in alertable]}"
    )


@pytest.mark.parametrize(
    "exc, expected_code",
    [
        (DomainError("blocked", code="CLAIM_EVIDENCE_BLOCKED"), "CLAIM_EVIDENCE_BLOCKED"),
        (asyncio.TimeoutError(), "JOB_TIMEOUT"),
        (RuntimeError("something nobody predicted"), "UNEXPECTED_ERROR"),
    ],
    ids=["domain_error", "job_timeout", "generic_handler"],
)
def test_every_terminal_failure_site_reaches_the_exceptions_table(
    run_failing_job, span, exc, expected_code
):
    """Without a recorded exception the `exceptions` table stays empty.

    That is the OTHER alert surface, and the one the production measurement
    found at zero for 24 hours. Passing `None` instead of the live exception --
    which the timeout branch used to do -- leaves it empty just as effectively
    as recording nothing, so this asserts an exception object actually arrived.
    """
    run_failing_job(exc)

    assert span.exceptions, (
        f"a {expected_code} generation recorded nothing on the span; the "
        "`exceptions` table stays empty and no alert on it can ever fire"
    )
    assert span.attributes.get("generation.failure_code") == expected_code


def test_a_failed_generation_leaves_an_audit_row(db, run_failing_job, span):
    """The durable half of the signal: a failure is queryable after the fact."""
    run_failing_job(DomainError("blocked", code="PROVIDER_RATE_LIMIT"))

    db.expire_all()
    rows = db.query(AIAuditLog).filter(AIAuditLog.patient_id == 90711).all()
    assert rows, "a failed generation left no audit trace"
    assert any(r.status == "failed" for r in rows)


def test_the_failure_audit_row_names_the_generations_clinic(db, run_failing_job, span):
    """The audit row is the job's clinic's, not the column's legacy default.

    ai_audit_logs.clinic_id exists only in the migrated schema (v106, server default 1,
    FK clinics). The model did not declare it, so every failure row was written as
    clinic 1: attributed to another tenant where clinic 1 exists, and refused by the
    foreign key (the audit row lost) where it does not.
    """
    run_failing_job(DomainError("blocked", code="PROVIDER_RATE_LIMIT"))

    db.expire_all()
    rows = (
        db.query(AIAuditLog)
        .filter(AIAuditLog.patient_id == 90711, AIAuditLog.action_type == "generation_failed")
        .all()
    )
    assert [row.clinic_id for row in rows] == [90712]


def test_a_failure_whose_terminal_write_is_fenced_out_writes_no_audit_row(
    db, run_failing_job, span, monkeypatch
):
    """P2-T4: a displaced claim that fails on its own matches no row in
    mark_failed (False), so nothing is audited."""

    async def _fenced_out(**kw):
        return False

    monkeypatch.setattr(run_failing_job.repo, "mark_failed", _fenced_out)
    run_failing_job(RuntimeError("a late failure after the claim was displaced"))

    db.expire_all()
    assert db.query(AIAuditLog).filter(AIAuditLog.patient_id == 90711).count() == 0


# ── A claim that no longer owns its job stops quietly (P2-T4 round 2) ──────

_CLAIMED_JOB = "claim-stops-quietly"
_REQUEST = SimpleNamespace(generation_stage="assess_patient_context")
_REAL_USAGE_RECORDERS = {
    "_record_failed_usage": worker._record_failed_usage,
    "_record_generation_usage": worker._record_generation_usage,
}


class _Provider:
    def __init__(self, during_call=None):
        self.calls = 0
        self._during_call = during_call

    async def call_with_tool(self, request):
        self.calls += 1
        if self._during_call is not None:
            self._during_call()
        return SimpleNamespace(
            tool_input={"ok": True}, input_tokens=10, output_tokens=5, model="gpt-5.6-terra"
        )


@pytest.fixture
def claimed_job(db, run_failing_job, monkeypatch):
    """A running job at its second claim, owned by this process, and the worker
    on the real Session so the finally's claim gates run for real."""
    tables = [PlanGenerationJob, PlanGenerationCall, PlanGenerationEvent, LLMUsageLog]
    create_tables(engine, [model.__table__ for model in tables])

    def _purge():
        for model in tables:
            column = model.id if model is PlanGenerationJob else model.job_id
            db.query(model).filter(column == _CLAIMED_JOB).delete(synchronize_session=False)
        db.commit()

    _purge()
    db.add(
        PlanGenerationJob(
            id=_CLAIMED_JOB,
            doctor_id=90710,
            clinic_id=90712,
            patient_id=90711,
            request_payload={},
            request_hash="claim-stops-quietly",
            status="running",
            worker_id=get_worker_id(),
            attempt_count=2,
        )
    )
    db.commit()
    monkeypatch.setattr(db, "close", lambda: None)
    monkeypatch.setattr(worker, "SessionLocal", lambda: db)
    for name, recorder in _REAL_USAGE_RECORDERS.items():
        monkeypatch.setattr(worker, name, recorder)
    yield
    _purge()


def _count(db, model) -> int:
    column = model.id if model is PlanGenerationJob else model.job_id
    return db.query(model).filter(column == _CLAIMED_JOB).count()


def _quiet_stop(caplog) -> tuple[list[str], int]:
    errors = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    stops = [
        r
        for r in caplog.records
        if r.levelno == logging.INFO and "plan_job_claim_displaced_stop" in r.getMessage()
    ]
    return errors, len(stops)


def test_a_displaced_claim_stops_quietly_at_its_next_dispatch(
    db, claimed_job, run_failing_job, span, caplog
):
    """The job row is at its second claim; this run still holds the first."""
    primary = _Provider()
    llm = RecordingLLMProvider(primary)

    async def _generate():
        return await llm.call_with_tool(_REQUEST)

    run_failing_job.repo.claimed_attempt = 1
    with caplog.at_level(logging.INFO):
        repo = run_failing_job(None, job_id=_CLAIMED_JOB, execute=_generate)

    assert _quiet_stop(caplog) == ([], 1)
    assert primary.calls == 0
    assert (repo.failed, repo.needs_input) == ([], 0)
    db.expire_all()
    row = db.get(PlanGenerationJob, _CLAIMED_JOB)
    assert (row.status, row.attempt_count) == ("running", 2)
    assert [_count(db, m) for m in (PlanGenerationCall, LLMUsageLog, PlanGenerationEvent)] == [
        0,
        0,
        0,
    ]
    assert db.query(AIAuditLog).filter(AIAuditLog.patient_id == 90711).count() == 0


def test_a_doctors_cancel_mid_run_stops_quietly_and_the_call_in_flight_still_finalises(
    db, claimed_job, run_failing_job, span, caplog
):
    def _doctor_cancels():
        with SessionLocal() as other:
            other.query(PlanGenerationJob).filter(PlanGenerationJob.id == _CLAIMED_JOB).update(
                {"status": "cancelled"}
            )
            other.commit()

    provider = _Provider(during_call=_doctor_cancels)
    llm = RecordingLLMProvider(provider)

    async def _generate():
        await llm.call_with_tool(_REQUEST)  # the doctor cancels while this call is in flight
        await llm.call_with_tool(_REQUEST)  # refused: the job is no longer running

    run_failing_job.repo.claimed_attempt = 2  # the current claim
    with caplog.at_level(logging.INFO):
        repo = run_failing_job(None, job_id=_CLAIMED_JOB, execute=_generate)

    assert _quiet_stop(caplog) == ([], 1)
    assert provider.calls == 1
    assert (repo.failed, repo.needs_input) == ([], 0)
    db.expire_all()
    calls = db.query(PlanGenerationCall).filter(PlanGenerationCall.job_id == _CLAIMED_JOB).all()
    assert [(call.attempt_no, call.outcome) for call in calls] == [(2, "completed")]
    assert db.get(PlanGenerationJob, _CLAIMED_JOB).status == "cancelled"
    # Its own spend is still booked: the finally's gates admit the current claim.
    assert _count(db, LLMUsageLog) == 1


def test_the_generic_handler_survives_an_unbound_classifier(run_failing_job, span, caplog):
    """The generic branch is `except Exception:` with no `as`, and its nested
    `_exc` is bound INSIDE a try whose import can fail. Reading that name would
    raise NameError inside the handler and turn a handled failure into an
    unhandled one -- in the one place that must never happen.

    Forced here by making the classifier import fail, so the nested try exits
    before `_exc` is ever bound. Executed rather than asserted on source text:
    the call must still record the live exception.
    """
    classifier = "app.services.llm_error_classifier"
    saved = sys.modules.pop(classifier, None)

    # A module that raises on attribute access is the faithful stand-in for
    # "the import inside that nested try failed", which is what leaves `_exc`
    # unbound while the handler still has to finish its job.
    class _Unavailable:
        def __getattr__(self, name):
            raise ImportError("classifier unavailable")

    sys.modules[classifier] = _Unavailable()
    try:
        with caplog.at_level(logging.INFO):
            repo = run_failing_job(RuntimeError("boom"))
    finally:
        if saved is not None:
            sys.modules[classifier] = saved
        else:
            sys.modules.pop(classifier, None)

    assert repo.failed and repo.failed[0][0] == "UNEXPECTED_ERROR", (
        "the handler raised instead of marking the job failed"
    )
    assert _alertable(caplog), "the failure was handled but produced no signal"
    assert span.exceptions, "the live exception never reached the span"


# ── The recorder itself ────────────────────────────────────────────────────


def test_it_logs_at_error_severity_and_names_the_code(caplog, span):
    """INFO and WARNING are not alertable; ERROR is."""
    with caplog.at_level(logging.INFO):
        worker._record_terminal_failure(job_id="j1", code="UNEXPECTED_ERROR")

    records = [r for r in caplog.records if _MARKER in r.getMessage()]
    assert records, "nothing was emitted at all"
    assert all(r.levelno >= logging.ERROR for r in records), (
        f"emitted at {[r.levelname for r in records]}; an alert rule on ERROR "
        "severity would never see it"
    )
    assert "code=UNEXPECTED_ERROR" in records[0].getMessage()
    assert "job_id=j1" in records[0].getMessage()


def test_it_records_safe_structural_cause_on_the_span(span):
    """Alertable telemetry must not export arbitrary exception prose/traceback."""
    boom = ValueError("boom")
    worker._record_terminal_failure(job_id="j2", code="PROVIDER_TIMEOUT", exc=boom)

    assert len(span.exceptions) == 1
    recorded = span.exceptions[0]
    assert recorded is not boom
    assert "ValueError" in str(recorded) and "boom" not in str(recorded)
    assert recorded.__traceback__ is None and recorded.__context__ is None
    assert span.attributes["generation.failure_code"] == "PROVIDER_TIMEOUT"
    assert span.attributes["generation.failure_type"] == "ValueError"


def test_nothing_is_recorded_on_a_span_that_is_not_recording(monkeypatch):
    """Telemetry that is off must not be written to; it is not an error path."""
    from opentelemetry import trace as otel_trace

    quiet = _RecordingSpan(recording=False)
    monkeypatch.setattr(otel_trace, "get_current_span", lambda *a, **k: quiet)

    worker._record_terminal_failure(job_id="j3", code="JOB_TIMEOUT", exc=ValueError("x"))

    assert quiet.exceptions == []
    assert quiet.attributes == {}


def test_it_cannot_convert_a_handled_failure_into_an_unhandled_one(caplog, monkeypatch):
    """Observability must never be able to raise. Called with a live exception,
    with no exception, and with telemetry itself exploding."""
    from opentelemetry import trace as otel_trace

    class _HostileSpan:
        def is_recording(self):
            raise RuntimeError("telemetry backend is down")

    monkeypatch.setattr(otel_trace, "get_current_span", lambda *a, **k: _HostileSpan())

    with caplog.at_level(logging.INFO):
        worker._record_terminal_failure(job_id="j1", code="UNEXPECTED_ERROR")
        try:
            raise ValueError("boom")
        except ValueError as e:
            worker._record_terminal_failure(job_id="j2", code="PROVIDER_TIMEOUT", exc=e)

    text = caplog.text
    assert "UNEXPECTED_ERROR" in text and "PROVIDER_TIMEOUT" in text, (
        "a telemetry outage silenced the log half of the signal too"
    )
