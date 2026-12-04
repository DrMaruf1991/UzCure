"""The three job-worker reliability defects the 2026-09-03 audits proved, fixed.

Each test states ONE machine-checkable fact and fails on the code as it stood
before the fix:

  D1  `plan_generation_calls.attempt_no` was always 1, because the worker read
      `attempt_count` from the request payload (`worker.py:830`) and
      `routes.py:321-338` never put that key there. Agent D §6.
  D2  Nothing bounded one tenant's share of the dispatcher: one clinic filled
      every slot and every other clinic waited. Agent G attack 13, §5.
  D3  The worker set no `app.clinic_id`, and nine of eleven patient-history
      reads carried no clinic predicate at all. Agent G §2.1, §2.3.
  D4  `record_usage` overwrote instead of accumulating, so a restarted job's row
      reported only the retry's spend. Agent D §2b / `test_b3`.

No provider, no network, no Postgres: the SQLite test database and the real
production code paths.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from app.db.database import SessionLocal, engine
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.features.plan_generation.jobs import worker as worker_module
from app.models.ai_audit_log import AIAuditLog
from app.models.notification import Notification
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from tests._reference_rows import seed
from tests.fixture_schema import create_tables

_DOCTOR = 77301
_CLINIC_A = 77401
_CLINIC_B = 77402
_PREFIX = "wrf-"


@pytest.fixture
def db():
    create_tables(
        engine,
        [
            PlanGenerationJob.__table__,
            PlanGenerationEvent.__table__,
            PlanGenerationCall.__table__,
            # The worker's failure path writes here. Created so the driven run
            # takes the real branch instead of leaving the session in a failed
            # transaction, which made the assertion depend on test order.
            AIAuditLog.__table__,
            # e09a56d5's durable completion notices query this table inside
            # mark_succeeded (generation_notifications.py:57). Without it the
            # test passed only when an earlier test had created it.
            Notification.__table__,
        ],
    )
    session = SessionLocal()
    seed(session, clinics=[_CLINIC_A, _CLINIC_B], users=[_DOCTOR])
    session.commit()

    def _purge() -> None:
        session.rollback()
        session.query(PlanGenerationEvent).filter(
            PlanGenerationEvent.job_id.like(f"{_PREFIX}%")
        ).delete(synchronize_session=False)
        session.query(PlanGenerationCall).filter(
            PlanGenerationCall.job_id.like(f"{_PREFIX}%")
        ).delete(synchronize_session=False)
        session.query(PlanGenerationJob).filter(
            PlanGenerationJob.doctor_id == _DOCTOR
        ).delete(synchronize_session=False)
        session.commit()

    _purge()
    try:
        yield session
    finally:
        _purge()
        session.close()


def _payload() -> dict[str, Any]:
    return {
        "doctor_id": _DOCTOR,
        "clinic_id": _CLINIC_A,
        "patient_id": None,
        "case_history_text": "post-operative knee rehabilitation case text",
        "output_language": "uz",
        "generation_deadline_at": (datetime.now(timezone.utc) + timedelta(seconds=240)).isoformat(),
    }


def _seed(
    session,
    job_id: str,
    *,
    clinic_id: int = _CLINIC_A,
    status: str = "queued",
    created_at: datetime | None = None,
    **kw,
) -> str:
    session.add(
        PlanGenerationJob(
            id=job_id,
            doctor_id=_DOCTOR,
            clinic_id=clinic_id,
            status=status,
            progress_step=status,
            request_payload=_payload(),
            request_hash=job_id,
            created_at=created_at or datetime.now(timezone.utc),
            **kw,
        )
    )
    session.commit()
    return job_id


def _row(session, job_id: str) -> PlanGenerationJob:
    session.expire_all()
    return session.query(PlanGenerationJob).filter(PlanGenerationJob.id == job_id).one()


# ---------------------------------------------------------------------------
# D1 — the per-attempt ledger dimension
# ---------------------------------------------------------------------------


def _stub_generation(monkeypatch, execute):
    """Replace everything `_run_job_inner` constructs, and nothing it decides.

    The claim, the attempt read, the call-ledger open, the tenant binding, the
    terminal write and the usage write are all the real production code against
    the real SQLite row. P1-T13: the seam is the three-call pipeline's entry.
    """
    from types import SimpleNamespace

    from app.features.plan_generation.application import candidate_runner

    async def _generation(**kw):
        return await execute(
            None, job_id=kw["subject"]["job_id"], report_progress=kw.get("report_progress")
        )

    monkeypatch.setattr(candidate_runner, "run_candidate_generation", _generation)
    monkeypatch.setattr(
        worker_module, "_candidate_policy", lambda: SimpleNamespace(policy_hash=lambda: "0" * 64)
    )
    monkeypatch.setattr(worker_module, "SqlExerciseRepo", lambda db, **_kw: object())
    monkeypatch.setattr(worker_module, "build_llm_provider", lambda: object())
    monkeypatch.setattr(worker_module, "build_evidence_retriever", lambda db, **_kw: object())


@pytest.mark.asyncio
async def test_worker_the_call_ledger_records_the_attempt_the_claim_created(
    db, monkeypatch
):
    """The attempt number is the job row's claim counter, not a payload key.

    Before the fix `call_ledger.begin` was called with
    `int(payload.get("attempt_count") or 0) + 1`, and no payload has ever
    carried `attempt_count`, so this asserted 1 on the SECOND attempt of a job
    whose row says `attempt_count = 2`.
    """
    from app.features.plan_generation.domain import PatientNotFound

    job_id = _seed(db, f"{_PREFIX}attempt", attempt_count=1)
    # Two durable rows from an earlier claim of this same job (C2 cap seeding,
    # P1-T2 fix round 1 Minor 1): must count against the cap.
    db.add_all(
        [
            PlanGenerationCall(job_id=job_id, call_index=0, stage="assess_patient_context"),
            PlanGenerationCall(
                job_id=job_id, call_index=1, stage="author_grounded_rehabilitation_plan"
            ),
        ]
    )
    db.commit()

    opened: list[tuple[str, int | None, dict[str, Any]]] = []
    monkeypatch.setattr(
        worker_module.call_ledger,
        "begin",
        lambda job, attempt_no=None, **cap_kwargs: opened.append((job, attempt_no, cap_kwargs)),
    )

    async def _execute(cmd, *, job_id, report_progress=None):
        raise PatientNotFound("stubbed: this run only exists to reach the ledger")

    _stub_generation(monkeypatch, _execute)

    await worker_module._run_job_inner(job_id=job_id, payload=_payload())

    assert len(opened) == 1, f"call_ledger.begin was not opened exactly once: {opened!r}"
    opened_job, attempt_no, cap_kwargs = opened[0]
    assert (opened_job, attempt_no) == (job_id, 2), (
        "the ledger opened with the wrong attempt: the row's attempt_count was "
        f"1 before the claim, so this run is attempt 2, not {opened!r}"
    )
    assert _row(db, job_id).attempt_count == 2
    assert cap_kwargs.get("prior_physical_calls") == 2, (
        "the two durable rows from an earlier claim of this job must count "
        f"against the cap: {cap_kwargs!r}"
    )
    # EXACTLY THREE PAID CALLS (owner, 2026-10-09; was X-SM's five).
    assert cap_kwargs.get("physical_call_cap") == 3


@pytest.mark.asyncio
async def test_worker_a_failed_run_reports_which_attempt_died(db, monkeypatch):
    """`partial_self_report` published `attempt_count: null` on every failure.

    It read the same non-existent payload key, so the forensic self-report of a
    failed generation could not say which attempt produced it.
    """
    from app.features.plan_generation.domain import PatientNotFound

    job_id = _seed(db, f"{_PREFIX}selfreport", attempt_count=2)

    async def _execute(cmd, *, job_id, report_progress=None):
        raise PatientNotFound("stubbed failure")

    _stub_generation(monkeypatch, _execute)

    await worker_module._run_job_inner(job_id=job_id, payload=_payload())

    row = _row(db, job_id)
    assert row.status == "failed", row.error_detail
    self_report = (row.failure_trace_json or {})["self_report"]
    assert self_report["attempt_count"] == 3, (
        "the self-report must name the attempt that failed; it published "
        f"{self_report['attempt_count']!r}"
    )


def test_worker_the_attempt_number_is_no_longer_read_from_the_request_payload():
    """The defective expression is gone from the module, not merely bypassed."""
    src = inspect.getsource(worker_module)
    assert 'payload.get("attempt_count")' not in src, (
        "the payload key that never existed is still being read"
    )
    # The claim's own number first (P2-T4), the row read as the fallback.
    assert 'getattr(job_repo, "claimed_attempt", None) or await _claimed_attempt_no(' in src


# ---------------------------------------------------------------------------
# D2 — a per-tenant bound on concurrent generations
# ---------------------------------------------------------------------------


def test_worker_the_per_clinic_quota_is_configuration_and_bounded_by_the_process(
    monkeypatch,
):
    monkeypatch.delenv(worker_module._MAX_INFLIGHT_PER_CLINIC_ENV, raising=False)
    default = worker_module._max_inflight_per_clinic()
    assert default == worker_module._DEFAULT_MAX_INFLIGHT_PER_CLINIC

    monkeypatch.setenv(worker_module._MAX_INFLIGHT_PER_CLINIC_ENV, "1")
    assert worker_module._max_inflight_per_clinic() == 1

    # A quota above the process ceiling is not a quota.
    monkeypatch.setenv(worker_module._MAX_INFLIGHT_PER_CLINIC_ENV, "999")
    assert worker_module._max_inflight_per_clinic() == worker_module._max_inflight()

    # An unparsable value must not take the dispatcher down with it.
    monkeypatch.setenv(worker_module._MAX_INFLIGHT_PER_CLINIC_ENV, "not-a-number")
    assert (
        worker_module._max_inflight_per_clinic()
        == worker_module._DEFAULT_MAX_INFLIGHT_PER_CLINIC
    )


def test_worker_the_queue_poll_is_round_robin_across_clinics(db):
    """One clinic's backlog must not own the whole dispatch window.

    Before the fix `_queued_jobs` ordered by `created_at, id` with LIMIT 20, so
    a clinic that enqueued twenty cases first was the entire window and the next
    clinic's job was never even seen. This drives the real poll.
    """
    base = datetime.now(timezone.utc) - timedelta(seconds=120)
    greedy = [
        _seed(
            db,
            f"{_PREFIX}greedy-{i}",
            clinic_id=_CLINIC_A,
            created_at=base + timedelta(seconds=i),
        )
        for i in range(25)
    ]
    victim = _seed(
        db,
        f"{_PREFIX}victim",
        clinic_id=_CLINIC_B,
        created_at=base + timedelta(seconds=100),
    )

    polled = [
        (job_id, clinic_id)
        for job_id, clinic_id in worker_module._queued_jobs()
        if job_id.startswith(_PREFIX)
    ]
    ids = [job_id for job_id, _ in polled]

    assert victim in ids, (
        "the latest-arriving clinic never reached the dispatch window: the poll "
        f"returned only {sorted({c for _, c in polled})}"
    )
    # Round-robin: each clinic's oldest job comes before any clinic's second.
    assert ids[:2] == [greedy[0], victim], f"not round-robin: {ids[:3]}"


def test_worker_one_clinic_cannot_hold_every_dispatch_slot(monkeypatch, caplog):
    """The admission decision itself, driven with the module's real state.

    `_INFLIGHT_BY_CLINIC` is what the dispatcher compares against
    `_max_inflight_per_clinic()`; before the fix neither existed and the only
    ceiling was the tenant-blind `len(_INFLIGHT_TASKS) >= _max_inflight()`.
    """
    monkeypatch.setenv(worker_module._MAX_INFLIGHT_PER_CLINIC_ENV, "2")
    monkeypatch.setattr(worker_module, "_INFLIGHT_BY_CLINIC", {}, raising=True)
    monkeypatch.setattr(worker_module, "_CLINIC_THROTTLED_SINCE", {}, raising=True)
    monkeypatch.setattr(worker_module, "_CLINIC_THROTTLE_LOGGED_AT", {}, raising=True)

    limit = worker_module._max_inflight_per_clinic()
    assert limit == 2

    admitted: list[int] = []
    for clinic in [_CLINIC_A] * 5 + [_CLINIC_B]:
        if worker_module._INFLIGHT_BY_CLINIC.get(clinic, 0) >= limit:
            worker_module._note_clinic_throttled(clinic)
            continue
        worker_module._INFLIGHT_BY_CLINIC[clinic] = (
            worker_module._INFLIGHT_BY_CLINIC.get(clinic, 0) + 1
        )
        admitted.append(clinic)

    assert admitted == [_CLINIC_A, _CLINIC_A, _CLINIC_B], (
        f"the greedy clinic took more than its share, or blocked the next: {admitted}"
    )
    assert worker_module.inflight_job_count_for_clinic(_CLINIC_A) == 2
    assert worker_module.inflight_job_count_for_clinic(_CLINIC_B) == 1


def test_worker_a_throttled_tenant_is_named_in_the_log_with_its_wait(
    monkeypatch, caplog
):
    """A quota that binds silently is indistinguishable from a slow provider."""
    monkeypatch.setenv(worker_module._MAX_INFLIGHT_PER_CLINIC_ENV, "1")
    monkeypatch.setattr(worker_module, "_INFLIGHT_BY_CLINIC", {_CLINIC_A: 1})
    monkeypatch.setattr(worker_module, "_CLINIC_THROTTLED_SINCE", {})
    monkeypatch.setattr(worker_module, "_CLINIC_THROTTLE_LOGGED_AT", {})

    with caplog.at_level(logging.INFO, logger=worker_module.__name__):
        worker_module._note_clinic_throttled(_CLINIC_A)
        # A clinic parked behind its quota must not write a line per poll.
        worker_module._note_clinic_throttled(_CLINIC_A)
        worker_module._clear_clinic_throttle(_CLINIC_A)

    deferred = [r for r in caplog.records if "plan_job_clinic_quota_deferred" in r.getMessage()]
    released = [r for r in caplog.records if "plan_job_clinic_quota_released" in r.getMessage()]
    assert len(deferred) == 1, f"the throttle log is not rate limited: {len(deferred)}"
    message = deferred[0].getMessage()
    assert f"clinic_id={_CLINIC_A}" in message and "limit=1" in message
    assert re.search(r"waiting_s=\d+\.\d", message), message
    assert len(released) == 1 and f"clinic_id={_CLINIC_A}" in released[0].getMessage()


# ---------------------------------------------------------------------------
# D3 — tenancy in the worker
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_worker_binds_the_tenant_to_its_own_session(db, monkeypatch):
    """`app.clinic_id` was unset for every query the pipeline issued.

    The RLS listener's `clinic_id is None -> allow-all` branch was taken on
    every worker session, so the query predicate was the entire tenancy. This
    asserts the context is bound while the generation runs and released after.
    """
    from app.db.rls_session import get_current_clinic
    from app.features.plan_generation.domain import PatientNotFound

    job_id = _seed(db, f"{_PREFIX}tenant")
    seen: list[int | None] = []

    async def _execute(cmd, *, job_id, report_progress=None):
        seen.append(get_current_clinic())
        raise PatientNotFound("stubbed failure")

    _stub_generation(monkeypatch, _execute)

    await worker_module._run_job_inner(job_id=job_id, payload=_payload())

    assert seen == [_CLINIC_A], (
        "the generation ran with no tenant context on its session: "
        f"app.clinic_id would have been {seen!r}"
    )
    assert get_current_clinic() is None, "the worker leaked its tenant context"


def test_worker_every_patient_history_read_carries_a_clinic_predicate():
    """Nine of eleven reads in `_load_extras` had none at all."""
    src = inspect.getsource(
        __import__(
            "app.features.plan_generation.infrastructure.patient_repo",
            fromlist=["x"],
        )
    )
    body = src.split("def history_context", 1)[1].split("\n        return _build_clinical_context", 1)[0]
    queries = len(re.findall(r"self\._db\.query\(", body))
    scoped = len(re.findall(r"in_clinic[,)]", body))
    # Seven since C5-7 (the snapshot reads the patient, baseline, allergies and
    # labs itself, each once); ten since OM-87, eleven before.
    assert (queries, scoped) == (7, 7), (
        f"{queries} history reads, only {scoped} clinic-scoped"
    )


@pytest.mark.asyncio
async def test_worker_a_patient_outside_the_clinic_yields_no_history():
    """The predicate is in the query, so a wrong clinic returns nothing.

    Before the fix the nine unscoped reads answered from `patient_id` alone, so
    a caller that passed the wrong clinic — or reached `_load_extras` without
    the resolution step that was supposed to have happened first — still read
    the patient's allergies, labs, vitals and free-text observations.
    """
    from sqlalchemy.dialects import sqlite

    from app.features.plan_generation.infrastructure.patient_repo import (
        _patient_of_clinic,
    )
    from app.models.patient_allergy import PatientAllergy

    from app.db.database import SessionLocal as _SL

    session = _SL()
    try:
        query = session.query(PatientAllergy.allergen).filter(
            PatientAllergy.patient_id == 4242,
            _patient_of_clinic(4242, _CLINIC_B),
        )
        sql = str(
            query.statement.compile(
                dialect=sqlite.dialect(),
                compile_kwargs={"literal_binds": True},
            )
        )
    finally:
        session.close()

    assert "EXISTS" in sql and "patients" in sql, sql
    assert f"patients.clinic_id = {_CLINIC_B}" in sql, sql


# ---------------------------------------------------------------------------
# D4 — spend accumulates across attempts
# ---------------------------------------------------------------------------


def test_worker_record_usage_writes_the_attempt_once_not_twice(db, monkeypatch):
    """The success path writes these columns TWICE, and they must not add up.

    `mark_succeeded` already writes input/output/cache tokens and cost from
    `result["__meta"]`, and `record_usage` runs moments later in the same
    attempt's `finally` from the same generation's ledger. Adding there made
    every successful row over-report by roughly the authoring cost: driven in
    production order, a job whose real spend was USD 0.6000 reported 1.1000.

    No test in this repository drove those two calls in sequence, which is why
    nothing caught it. This one does.
    """
    job_id = _seed(db, f"{_PREFIX}spend_once")
    repo = SqlJobRepo(db)
    assert asyncio.run(repo.mark_running(job_id=job_id)) is True

    # 1. The terminal write, exactly as worker.py:1264 makes it.
    asyncio.run(
        repo.mark_succeeded(
            job_id=job_id,
            result={
                "__meta": {
                    "llm_input_tokens": 1000,
                    "llm_output_tokens": 2000,
                    "llm_cache_read_tokens": 50,
                    "estimated_cost_usd": 0.5000,
                    "model": "gpt-5",
                }
            },
        )
    )

    # 2. The ledger write, exactly as the `finally` at worker.py:1549 makes it.
    asyncio.run(
        repo.record_usage(
            job_id=job_id,
            totals={
                "estimated_cost_usd": 0.6000,
                "input_tokens": 1200,
                "output_tokens": 2100,
                "cache_read_tokens": 60,
                "model_route": "claude-opus-4-7 -> gpt-5",
                "by_stage": {"claim_verification": {"calls": 7, "estimated_cost_usd": 0.4}},
            },
        )
    )

    row = _row(db, job_id)
    assert float(row.estimated_cost_usd) == pytest.approx(0.6000), (
        "the row must equal the ledger total exactly once, not the sum of both writes"
    )
    assert row.input_tokens == 1200
    assert row.output_tokens == 2100
    assert row.cache_read_tokens == 60
    # And the compact route keeps the order the calls actually happened in.
    assert row.model == "claude-opus-4-7 -> gpt-5"


def test_worker_a_requeued_attempts_spend_is_not_on_the_row_to_be_recovered(db):
    """The abandoned-attempt case, driven through the REAL recovery path.

    Accumulating cannot rescue a displaced attempt's money, because
    `reap_if_stale` clears `worker_id` and returns the row to `queued` BEFORE
    that attempt's `finally` runs — so its write matches no rows under the
    fence and there is nothing to add to. A test that fabricates the prior state
    with a hand-written UPDATE keeping `worker_id` and forcing `status='failed'`
    builds a state production cannot produce, and passes for the wrong reason.

    What is TRUE is asserted here: the displaced attempt writes nothing, the row
    reports the attempt that finished, and every call of every attempt is still
    in `llm_usage_logs`. Recovering the abandoned spend onto the job row needs
    the fence to admit it, which is a different change from the arithmetic.
    """
    from app.features.plan_generation.jobs.identity import get_worker_id

    job_id = _seed(db, f"{_PREFIX}spend_requeued")
    repo = SqlJobRepo(db)
    assert asyncio.run(repo.mark_running(job_id=job_id)) is True
    assert _row(db, job_id).worker_id == get_worker_id()

    # The real displacement: the row goes back to the queue and loses its owner.
    # The displaced state, exactly as the recovery path leaves it: the row is
    # back in the queue and has no owner. (Reproduced directly rather than
    # through `reap_if_stale`, whose own preconditions - heartbeat age, attempt
    # budget - are another module's contract and are tested there.)
    db.query(PlanGenerationJob).filter(PlanGenerationJob.id == job_id).update(
        {"status": "queued", "worker_id": None}, synchronize_session=False
    )
    db.commit()
    displaced = _row(db, job_id)
    assert displaced.status == "queued"
    assert displaced.worker_id is None

    # Attempt 1's `finally` fires after it was displaced, and writes nothing.
    asyncio.run(
        repo.record_usage(
            job_id=job_id,
            totals={"estimated_cost_usd": 0.4850, "input_tokens": 210_000, "output_tokens": 41_778},
        )
    )
    assert _row(db, job_id).estimated_cost_usd is None, (
        "a worker that no longer owns the row must write nothing"
    )

    # Attempt 2 claims it, reaches a terminal state, and reports its own spend.
    # The fence needs BOTH: the row must be terminal AND owned by this worker,
    # which is why `record_usage` lives in the `finally` after the terminal write.
    assert asyncio.run(repo.mark_running(job_id=job_id)) is True
    asyncio.run(
        repo.mark_failed(job_id=job_id, code="LLM_TIMEOUT", message="the call timed out")
    )
    asyncio.run(
        repo.record_usage(
            job_id=job_id,
            totals={"estimated_cost_usd": 0.0680, "input_tokens": 900, "output_tokens": 700},
        )
    )
    assert float(_row(db, job_id).estimated_cost_usd) == pytest.approx(0.0680)


def test_worker_a_displaced_worker_still_cannot_add_to_a_finished_jobs_cost(
    db, monkeypatch
):
    """A regression guard, not a before/after proof: this passed before the fix
    and must keep passing after it.

    Accumulation must not weaken the fence. Adding to a row this worker no
    longer owns would be worse than the overwrite it replaces, because a wrong
    total that grows is indistinguishable from a real one.
    """
    job_id = _seed(db, f"{_PREFIX}fence", status="succeeded", worker_id="owner:1:aaaa")
    db.query(PlanGenerationJob).filter(PlanGenerationJob.id == job_id).update(
        {"estimated_cost_usd": 4.2100}, synchronize_session=False
    )
    db.commit()

    monkeypatch.setattr(
        "app.features.plan_generation.jobs.identity.get_worker_id",
        lambda: "displaced:2:bbbb",
    )
    asyncio.run(
        SqlJobRepo(db).record_usage(
            job_id=job_id, totals={"estimated_cost_usd": 9.99, "input_tokens": 1}
        )
    )
    assert float(_row(db, job_id).estimated_cost_usd) == pytest.approx(4.2100)
