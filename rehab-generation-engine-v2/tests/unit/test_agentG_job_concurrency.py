"""Agent G — adversarial attacks on the plan-generation job layer.

Every test here is an ATTACK, not a demonstration. The subject is the real
`SqlJobRepo` compare-and-swap machinery in
`app/features/plan_generation/infrastructure/job_repo.py` and the real
`plan_generation_jobs` model, driven over the repo's own public methods.

Runs on the default SQLite test engine, so it executes in CI rather than
skipping like `tests/features/plan_generation/**` (which all carry
`skipif "sqlite" in DATABASE_URL`). The mechanisms under attack -- rowcount from
a conditional UPDATE, and the partial UNIQUE index `uq_plan_job_inflight_hash`
(declared with BOTH `postgresql_where` and `sqlite_where`,
app/models/plan_generation_job.py:31-39) -- are expressed identically on both
engines, so a SQLite verdict here is a real verdict about the guard.

NO network, NO provider, NO live database.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.exc import IntegrityError
from app.services.generation_episode import GenerationEpisodeInFlight

from app.db.database import Base, SessionLocal, engine
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.models.plan_generation_job import PlanGenerationJob
from tests.conftest_sqlite_helper import create_all_sqlite_safe

WORKER_A = "hostA:1001:aaaaaaaa"
WORKER_B = "hostB:2002:bbbbbbbb"

CLINIC_ONE = 90001
CLINIC_TWO = 90002
DOCTOR_ONE = 90011
DOCTOR_TWO = 90012
PATIENT_ONE = 90021


@pytest.fixture()
def sessions():
    """Two INDEPENDENT sessions: one per simulated worker process."""
    from tests.support import ensure_patient_row, ensure_referenced_rows

    create_all_sqlite_safe(engine, Base)
    a, b, admin = SessionLocal(), SessionLocal(), SessionLocal()
    admin.query(PlanGenerationJob).filter(
        PlanGenerationJob.clinic_id.in_([CLINIC_ONE, CLINIC_TWO])
    ).delete(synchronize_session=False)
    # Both clinics, both doctors and the patient the payload names must exist:
    # plan_generation_jobs and the episode rows it writes carry real foreign
    # keys. SQLite ignored them, so this file exercised real concurrency
    # semantics on a database that enforced none of the constraints.
    for clinic, doctor in ((CLINIC_ONE, DOCTOR_ONE), (CLINIC_TWO, DOCTOR_TWO)):
        ensure_referenced_rows(admin, clinic_id=clinic, user_id=doctor, role="doctor")
    for offset in range(0, 8):  # tests fan out over PATIENT_ONE + i
        ensure_patient_row(admin, patient_id=PATIENT_ONE + offset, clinic_id=CLINIC_ONE)
    ensure_patient_row(admin, patient_id=PATIENT_ONE + 100, clinic_id=CLINIC_TWO)
    admin.commit()
    try:
        yield a, b, admin
    finally:
        for s in (a, b, admin):
            s.rollback()
            s.close()


def _payload(text: str = "case text") -> dict:
    return {
        "doctor_id": DOCTOR_ONE,
        "clinic_id": CLINIC_ONE,
        "patient_id": PATIENT_ONE,
        "case_history_text": text,
        "output_language": "en",
    }


async def _make_queued(repo: SqlJobRepo, *, doctor=DOCTOR_ONE, clinic=CLINIC_ONE, h=None):
    return await repo.create(
        doctor_id=doctor,
        clinic_id=clinic,
        request_payload={**_payload(), "clinic_id": clinic, "patient_id": PATIENT_ONE + 100 if clinic == CLINIC_TWO else PATIENT_ONE},
        request_hash=h or uuid.uuid4().hex,
    )


# ── ATTACK 1: two workers claim one queued job ────────────────────────────


@pytest.mark.asyncio
async def test_agentG_two_workers_cannot_both_claim_one_job(sessions):
    """One queued row, two processes. Exactly one may generate."""
    sa, sb, admin = sessions
    rec = await _make_queued(SqlJobRepo(sa))

    a_won = await SqlJobRepo(sa).mark_running(job_id=rec.job_id, worker_id=WORKER_A)
    b_won = await SqlJobRepo(sb).mark_running(job_id=rec.job_id, worker_id=WORKER_B)

    assert [a_won, b_won] == [True, False], (
        "Both workers claimed the same job -> one clinical request, two paid "
        f"generations. a_won={a_won} b_won={b_won}"
    )
    row = admin.query(PlanGenerationJob).filter_by(id=rec.job_id).one()
    assert row.worker_id == WORKER_A
    assert row.attempt_count == 1, "the losing claim must not consume attempt budget"


@pytest.mark.asyncio
async def test_agentG_concurrent_claim_race_yields_exactly_one_winner(sessions):
    """Same attack, run through the event loop rather than in sequence."""
    sa, sb, admin = sessions
    rec = await _make_queued(SqlJobRepo(sa))

    results = await asyncio.gather(
        SqlJobRepo(sa).mark_running(job_id=rec.job_id, worker_id=WORKER_A),
        SqlJobRepo(sb).mark_running(job_id=rec.job_id, worker_id=WORKER_B),
        return_exceptions=True,
    )
    winners = [r for r in results if r is True]
    assert len(winners) == 1, f"expected exactly one winner, got {results!r}"


# ── ATTACK 2: the displaced worker tries to write a result ────────────────


@pytest.mark.asyncio
async def test_agentG_displaced_worker_cannot_persist_a_plan(sessions):
    """A stale worker that lost its lease must not clobber the live owner."""
    sa, sb, admin = sessions
    rec = await _make_queued(SqlJobRepo(sa))
    assert await SqlJobRepo(sa).mark_running(job_id=rec.job_id, worker_id=WORKER_A)

    # The row is reaped and re-claimed by B while A is still generating.
    admin.query(PlanGenerationJob).filter_by(id=rec.job_id).update(
        {"status": "queued", "worker_id": None, "heartbeat_at": None, "started_at": None},
        synchronize_session=False,
    )
    admin.commit()
    assert await SqlJobRepo(sb).mark_running(job_id=rec.job_id, worker_id=WORKER_B)

    a_wrote = await SqlJobRepo(sa).mark_succeeded(
        job_id=rec.job_id, result={"phases": ["A"], "__meta": {}}, worker_id=WORKER_A
    )
    assert a_wrote is False, "the displaced worker persisted a plan over the live owner"

    b_wrote = await SqlJobRepo(sb).mark_succeeded(
        job_id=rec.job_id, result={"phases": ["B"], "__meta": {}}, worker_id=WORKER_B
    )
    assert b_wrote is True
    admin.expire_all()
    row = admin.query(PlanGenerationJob).filter_by(id=rec.job_id).one()
    assert row.result_json["phases"] == ["B"]


@pytest.mark.asyncio
async def test_agentG_heartbeat_from_a_non_owner_is_refused(sessions):
    """The only signal a displaced worker has that it must stop."""
    sa, sb, _ = sessions
    rec = await _make_queued(SqlJobRepo(sa))
    assert await SqlJobRepo(sa).mark_running(job_id=rec.job_id, worker_id=WORKER_A)

    assert await SqlJobRepo(sa).heartbeat(job_id=rec.job_id, worker_id=WORKER_A) is True
    assert await SqlJobRepo(sb).heartbeat(job_id=rec.job_id, worker_id=WORKER_B) is False


# ── ATTACK 3: cancellation racing completion ──────────────────────────────


@pytest.mark.asyncio
async def test_agentG_cancel_beats_a_completing_worker(sessions):
    """A doctor cancels; the worker finishes a millisecond later."""
    sa, _, admin = sessions
    rec = await _make_queued(SqlJobRepo(sa))
    assert await SqlJobRepo(sa).mark_running(job_id=rec.job_id, worker_id=WORKER_A)

    cancelled = await SqlJobRepo(admin).cancel(
        job_id=rec.job_id, doctor_id=DOCTOR_ONE, clinic_id=CLINIC_ONE
    )
    assert cancelled is True

    wrote = await SqlJobRepo(sa).mark_succeeded(
        job_id=rec.job_id, result={"phases": [], "__meta": {}}, worker_id=WORKER_A
    )
    assert wrote is False, "a cancelled job was resurrected as succeeded"
    admin.expire_all()
    assert admin.query(PlanGenerationJob).filter_by(id=rec.job_id).one().status == "cancelled"


@pytest.mark.asyncio
async def test_agentG_cancel_after_success_does_not_reopen_the_job(sessions):
    """The opposite order: success first, cancel second."""
    sa, _, admin = sessions
    rec = await _make_queued(SqlJobRepo(sa))
    assert await SqlJobRepo(sa).mark_running(job_id=rec.job_id, worker_id=WORKER_A)
    assert await SqlJobRepo(sa).mark_succeeded(
        job_id=rec.job_id, result={"phases": [], "__meta": {}}, worker_id=WORKER_A
    )
    assert (
        await SqlJobRepo(admin).cancel(
            job_id=rec.job_id, doctor_id=DOCTOR_ONE, clinic_id=CLINIC_ONE
        )
        is False
    )


@pytest.mark.asyncio
async def test_agentG_cancel_is_tenant_scoped(sessions):
    """Clinic 2 must not be able to cancel clinic 1's generation."""
    sa, _, admin = sessions
    rec = await _make_queued(SqlJobRepo(sa))
    assert (
        await SqlJobRepo(admin).cancel(
            job_id=rec.job_id, doctor_id=DOCTOR_ONE, clinic_id=CLINIC_TWO
        )
        is False
    )
    assert (
        await SqlJobRepo(admin).cancel(
            job_id=rec.job_id, doctor_id=DOCTOR_TWO, clinic_id=CLINIC_ONE
        )
        is False
    )


# ── ATTACK 4: cross-clinic concurrency and the idempotency index ──────────


@pytest.mark.asyncio
async def test_agentG_identical_hash_in_two_clinics_is_two_jobs(sessions):
    """The in-flight uniqueness must be SCOPED, not global.

    A global unique on request_hash would let clinic A's submission silently
    suppress clinic B's identical one -- a cross-tenant denial of service AND a
    job-id leak.
    """
    sa, _, admin = sessions
    shared = uuid.uuid4().hex
    one = await _make_queued(SqlJobRepo(sa), clinic=CLINIC_ONE, h=shared)
    two = await _make_queued(SqlJobRepo(sa), clinic=CLINIC_TWO, h=shared)
    assert one.job_id != two.job_id
    assert (
        admin.query(PlanGenerationJob).filter(PlanGenerationJob.request_hash == shared).count()
        == 2
    )


@pytest.mark.asyncio
async def test_agentG_duplicate_inflight_submit_is_rejected_by_the_index(sessions):
    """Two identical in-flight jobs for one doctor+clinic = two Opus bills."""
    sa, _, admin = sessions
    shared = uuid.uuid4().hex
    await _make_queued(SqlJobRepo(sa), h=shared)
    with pytest.raises(GenerationEpisodeInFlight):
        await _make_queued(SqlJobRepo(sa), h=shared)
    sa.rollback()


@pytest.mark.asyncio
async def test_agentG_two_doctors_same_clinic_same_patient_are_one_generation(sessions):
    """ATTACK, FIXED 2026-09-12 (program C6). This test asserted the double bill.

    Two clinicians in the SAME clinic submitting the SAME patient's case used
    to produce two independent jobs and two full paid generations, because
    `uq_plan_job_inflight_hash` has doctor_id in its key. The partial unique
    index `uq_plan_job_patient_single_flight` on (clinic_id, patient_id) over
    queued|running rows now refuses the second, whoever submits it.
    """
    sa, _, admin = sessions
    shared = uuid.uuid4().hex
    await _make_queued(SqlJobRepo(sa), doctor=DOCTOR_ONE, h=shared)
    with pytest.raises(GenerationEpisodeInFlight):
        await _make_queued(SqlJobRepo(sa), doctor=DOCTOR_TWO, h=shared)
    sa.rollback()
    inflight = (
        admin.query(PlanGenerationJob)
        .filter(
            PlanGenerationJob.clinic_id == CLINIC_ONE,
            PlanGenerationJob.request_hash == shared,
            PlanGenerationJob.status.in_(("queued", "running")),
        )
        .count()
    )
    assert inflight == 1, "one clinical question, one in-flight paid generation"


@pytest.mark.asyncio
async def test_agentG_terminal_job_does_not_block_a_resubmission(sessions):
    """The partial predicate must exclude terminal rows, or a doctor can never
    regenerate the same case."""
    sa, _, admin = sessions
    shared = uuid.uuid4().hex
    first = await _make_queued(SqlJobRepo(sa), h=shared)
    assert await SqlJobRepo(sa).mark_running(job_id=first.job_id, worker_id=WORKER_A)
    await SqlJobRepo(sa).mark_failed(
        job_id=first.job_id, code="PROVIDER_TIMEOUT", message="x", worker_id=WORKER_A
    )
    second = await _make_queued(SqlJobRepo(sa), h=shared)
    assert second.job_id != first.job_id


# ── ATTACK 5: N concurrent generations across clinics ─────────────────────


@pytest.mark.asyncio
async def test_agentG_n_concurrent_creations_across_clinics_stay_isolated(sessions):
    """20 concurrent enqueues from 4 clinics: ids unique, tenancy intact."""
    sa, _, admin = sessions
    from tests.support import ensure_patient_row, ensure_referenced_rows

    clinics = [CLINIC_ONE, CLINIC_TWO, CLINIC_ONE + 10, CLINIC_TWO + 10]
    admin.query(PlanGenerationJob).filter(PlanGenerationJob.clinic_id.in_(clinics)).delete(
        synchronize_session=False
    )
    # This test invents its own clinics, doctors and patients on top of the
    # fixture's, so it has to create them. The two derived clinic ids happen to
    # equal DOCTOR_ONE and DOCTOR_TWO — harmless, since clinics and users are
    # different tables, but it is why seeding only the fixture's ids is not enough.
    for clinic in clinics:
        ensure_referenced_rows(admin, clinic_id=clinic)
    for i in range(20):
        ensure_referenced_rows(admin, user_id=DOCTOR_ONE + i, role="doctor")
        ensure_patient_row(admin, patient_id=PATIENT_ONE + i, clinic_id=clinics[i % len(clinics)])
    admin.commit()

    async def _one(i: int):
        session = SessionLocal()
        try:
            return await SqlJobRepo(session).create(
                doctor_id=DOCTOR_ONE + i,
                clinic_id=clinics[i % len(clinics)],
                # One patient each: C6 allows one in-flight job per patient.
                request_payload={**_payload(f"case {i}"), "patient_id": PATIENT_ONE + i},
                request_hash=uuid.uuid4().hex,
            )
        finally:
            session.close()

    recs = await asyncio.gather(*[_one(i) for i in range(20)])
    assert len({r.job_id for r in recs}) == 20

    admin.expire_all()
    for clinic in clinics:
        rows = (
            admin.query(PlanGenerationJob)
            .filter(PlanGenerationJob.clinic_id == clinic)
            .all()
        )
        assert rows, f"clinic {clinic} lost its jobs"
        assert all(r.clinic_id == clinic for r in rows)

    admin.query(PlanGenerationJob).filter(PlanGenerationJob.clinic_id.in_(clinics)).delete(
        synchronize_session=False
    )
    admin.commit()


@pytest.mark.asyncio
async def test_agentG_a_single_clinic_no_longer_fills_every_dispatcher_slot(sessions):
    """ATTACK, FIXED 2026-09-03. This test asserted the starvation.

    `_max_inflight()` bounds the WHOLE process and had no tenant term, and
    `_queued_jobs` ordered by `created_at` across every clinic with no fairness
    term, so a clinic that enqueued N jobs occupied every slot and every other
    clinic waited behind it. Both halves were needed: a quota alone leaves the
    victim's row outside a window the greedy clinic still fills.

    The plain `created_at` ordering below is kept as the statement of what the
    old poll returned — the greedy clinic's rows ARE the head of that order.
    What changed is what the dispatcher polls and admits: `_queued_jobs` now
    ranks each clinic's queue independently, and admission is bounded per
    clinic. Both are asserted here against the real functions.
    """
    sa, _, admin = sessions
    from app.core.config import get_settings

    limit = max(1, int(get_settings().PLAN_GENERATION_MAX_INFLIGHT))
    admin.query(PlanGenerationJob).filter(
        PlanGenerationJob.clinic_id.in_([CLINIC_ONE, CLINIC_TWO])
    ).delete(synchronize_session=False)
    admin.commit()

    repo = SqlJobRepo(sa)
    base = datetime.now(timezone.utc) - timedelta(seconds=limit + 5)
    greedy = []
    for i in range(limit + 2):
        rec = await repo.create(
            doctor_id=DOCTOR_ONE,
            clinic_id=CLINIC_ONE,
            # One patient each: C6 allows one in-flight job per patient.
            request_payload={**_payload(f"greedy {i}"), "patient_id": PATIENT_ONE + i},
            request_hash=uuid.uuid4().hex,
        )
        greedy.append(rec.job_id)
    victim = await repo.create(
        doctor_id=DOCTOR_TWO,
        clinic_id=CLINIC_TWO,
        request_payload={**_payload("victim"), "clinic_id": CLINIC_TWO, "patient_id": PATIENT_ONE + 100},
        request_hash=uuid.uuid4().hex,
    )
    # SQLite's CURRENT_TIMESTAMP has one-second granularity, so every row above
    # shares a created_at and `ORDER BY created_at, id` tie-breaks on a random
    # UUID. Stamp the true arrival order -- the greedy clinic first, the victim
    # last -- which is what Postgres's microsecond now() produces on its own.
    for offset, job_id in enumerate(greedy):
        admin.query(PlanGenerationJob).filter_by(id=job_id).update(
            {"created_at": base + timedelta(seconds=offset)}, synchronize_session=False
        )
    admin.query(PlanGenerationJob).filter_by(id=victim.job_id).update(
        {"created_at": base + timedelta(seconds=len(greedy) + 1)}, synchronize_session=False
    )
    admin.commit()

    # The dispatcher's exact poll, restricted to this test's rows.
    head = (
        admin.query(PlanGenerationJob)
        .filter(
            PlanGenerationJob.status == "queued",
            PlanGenerationJob.worker_id.is_(None),
            PlanGenerationJob.clinic_id.in_([CLINIC_ONE, CLINIC_TWO]),
        )
        .order_by(PlanGenerationJob.created_at, PlanGenerationJob.id)
        .limit(limit)
        .all()
    )
    assert victim.job_id not in {r.id for r in head}, (
        "unexpected: the victim clinic reached the old FIFO window"
    )
    assert {r.clinic_id for r in head} == {CLINIC_ONE}, (
        "the plain created_at order is still greedy-first; that is the order "
        "the dispatcher no longer uses"
    )

    # What the dispatcher actually polls now: every clinic's oldest job first.
    from app.features.plan_generation.jobs.worker import (
        _max_inflight,
        _max_inflight_per_clinic,
        _queued_jobs,
    )

    polled = [
        (job_id, clinic_id)
        for job_id, clinic_id in _queued_jobs()
        if clinic_id in (CLINIC_ONE, CLINIC_TWO)
    ]
    assert victim.job_id in {job_id for job_id, _ in polled}, (
        "the victim clinic is still outside the dispatch window"
    )
    assert [c for _, c in polled][:2] == [CLINIC_ONE, CLINIC_TWO], (
        f"the poll is not round-robin across clinics: {polled[:3]}"
    )

    # And what it admits: one clinic cannot hold the whole process.
    assert 1 <= _max_inflight_per_clinic() <= _max_inflight()
    assert _max_inflight_per_clinic() < limit + 2, (
        "the greedy clinic's whole backlog would still be admitted at once"
    )
