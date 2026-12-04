"""The job queue when more than one thing wants the same slot.

Eleven sequential enqueues were already shown to be claimed and to reach
terminal states. Sequential enqueues cannot answer either question a queue
exists to answer, and this file answers both against a real database.

TWO WORKERS, ONE JOB. A lost claim here is not a lost message: `mark_running`'s
own docstring records what it cost before the guard existed -- "a second process
got there first during an overlapped container recycle... one job, two Opus
bills" -- so a double claim spends real money twice and produces two candidate
plans for one clinical question. The guard is an atomic compare-and-swap,
UPDATE ... WHERE id = ? AND status = 'queued', with the rowcount as the answer.
Eight threads on eight separate connections with eight distinct worker ids are
released together by a barrier, so they collide inside Postgres rather than
politely queueing behind one another in Python.

Three things are asserted, because "exactly one True" alone would also be
satisfied by a queue that simply loses the job: exactly one caller is told it
won; the job ends up running owned by that winner; and attempt_count advanced by
exactly one. The last is the one a naive test misses -- attempt_count is the
per-claim fence token that later writes are checked against, so a second claim
that overwrote worker_id while leaving status 'running' would pass a "job is
running" check while quietly stealing the fence.

ONE CLINIC, EVERYONE ELSE'S SLOTS. The dispatch window is not global FIFO. A
2026-09-03 adversarial audit found all six head-of-queue rows belonging to one
clinic, and the fix ranks each clinic's own queue and starts that rank at what
the clinic already runs, so a backlogged tenant cannot own the window. That is
the backpressure half of this row, and the second half of this file exercises
it: a clinic already running three jobs enqueues first, a quiet clinic enqueues
after it, and the quiet clinic's job must still be dispatched first.

Requires Postgres: both halves are about row-level concurrency and tenant
ranking, and neither means anything on a database that serialises writes.
"""
import asyncio
import os
import threading
import uuid

import pytest

from app.db.database import SessionLocal
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.models.plan_generation_job import PlanGenerationJob

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.getenv("TEST_DATABASE_URL"), reason="needs the gate database"
    ),
]

WORKERS = 8


@pytest.fixture
def queued_job():
    """One job sitting in 'queued', plus the clinic and doctor it belongs to."""
    from app.models.clinic import Clinic
    from app.models.user import User

    db = SessionLocal()
    try:
        clinic = Clinic(name="Claim Race Clinic", slug="claim-race-clinic")
        db.add(clinic)
        db.flush()
        doctor = User(role="doctor")
        db.add(doctor)
        db.flush()

        job = PlanGenerationJob(
            id=uuid.uuid4().hex,
            doctor_id=doctor.id,
            clinic_id=clinic.id,
            status="queued",
            request_payload={"patient_id": None, "note": "claim race fixture"},
            request_hash=uuid.uuid4().hex,
            attempt_count=0,
        )
        db.add(job)
        db.commit()
        yield job.id
    finally:
        db.close()


def _claim(job_id, worker_id, barrier, results, errors):
    """One worker: its own connection, its own event loop, released by the barrier."""
    db = SessionLocal()
    try:
        repo = SqlJobRepo(db)
        barrier.wait(timeout=30)
        won = asyncio.run(repo.mark_running(job_id=job_id, worker_id=worker_id))
        results.append((worker_id, bool(won)))
    except Exception as exc:  # recorded, never swallowed -- see the assert below
        errors.append((worker_id, repr(exc)))
    finally:
        db.close()


@pytest.fixture
def race_result(queued_job):
    barrier = threading.Barrier(WORKERS)
    results, errors = [], []
    threads = [
        threading.Thread(
            target=_claim,
            args=(queued_job, f"race-worker-{i}", barrier, results, errors),
        )
        for i in range(WORKERS)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)

    db = SessionLocal()
    try:
        row = (
            db.query(
                PlanGenerationJob.status,
                PlanGenerationJob.worker_id,
                PlanGenerationJob.attempt_count,
            )
            .filter(PlanGenerationJob.id == queued_job)
            .one()
        )
        yield {
            "job_id": queued_job,
            "results": results,
            "errors": errors,
            "status": row[0],
            "worker_id": row[1],
            "attempt_count": row[2],
        }
    finally:
        db.close()


class TestOneJobIsClaimedOnce:
    def test_every_worker_got_an_answer(self, race_result):
        """Guards the assertions below from passing because threads died."""
        assert not race_result["errors"], (
            f"workers raised instead of losing cleanly: {race_result['errors']}"
        )
        assert len(race_result["results"]) == WORKERS, (
            f"only {len(race_result['results'])} of {WORKERS} workers reported"
        )

    def test_exactly_one_worker_is_told_it_won(self, race_result):
        winners = [w for w, won in race_result["results"] if won]
        assert len(winners) == 1, (
            f"{len(winners)} of {WORKERS} workers were told they claimed the job "
            f"({winners}); each would run a full generation and bill for it"
        )

    def test_the_job_is_running_and_owned_by_that_winner(self, race_result):
        winners = [w for w, won in race_result["results"] if won]
        assert race_result["status"] == "running", (
            f"after {WORKERS} concurrent claims the job is {race_result['status']!r}; "
            f"a queue that loses the job also reports one winner"
        )
        assert race_result["worker_id"] == winners[0], (
            f"the job is owned by {race_result['worker_id']!r} but "
            f"{winners[0]!r} was told it won"
        )

    def test_the_claim_token_advanced_exactly_once(self, race_result):
        """attempt_count is the per-claim fence later writes are checked against."""
        assert race_result["attempt_count"] == 1, (
            f"attempt_count is {race_result['attempt_count']} after one successful "
            f"claim of a fresh job; two increments hand two runs the same right to "
            f"write under claim_fence()"
        )


class TestALostClaimStaysLost:
    def test_a_second_claim_after_the_race_is_refused(self, race_result):
        """The job is no longer 'queued', so the compare-and-swap must fail."""
        db = SessionLocal()
        try:
            won = asyncio.run(
                SqlJobRepo(db).mark_running(
                    job_id=race_result["job_id"], worker_id="late-worker"
                )
            )
            assert won is False, (
                "a worker arriving after the job was claimed was told it won"
            )
        finally:
            db.close()

        db = SessionLocal()
        try:
            owner, attempts = (
                db.query(PlanGenerationJob.worker_id, PlanGenerationJob.attempt_count)
                .filter(PlanGenerationJob.id == race_result["job_id"])
                .one()
            )
            assert owner == race_result["worker_id"], "the late worker stole ownership"
            assert attempts == race_result["attempt_count"], (
                "a refused claim still advanced the fence token"
            )
        finally:
            db.close()


class TestABackloggedClinicDoesNotOwnTheWindow:
    """The backpressure half: fair-share ranking across tenants."""

    @pytest.fixture
    def two_clinics(self):
        from app.models.clinic import Clinic
        from app.models.user import User

        db = SessionLocal()
        try:
            made = {}
            for key, name in (("busy", "Backlogged Clinic"), ("quiet", "Quiet Clinic")):
                clinic = Clinic(name=name, slug=name.lower().replace(" ", "-"))
                db.add(clinic)
                db.flush()
                doctor = User(role="doctor")
                db.add(doctor)
                db.flush()
                made[key] = (clinic.id, doctor.id)

            def enqueue(key, status):
                clinic_id, doctor_id = made[key]
                job = PlanGenerationJob(
                    id=uuid.uuid4().hex,
                    doctor_id=doctor_id,
                    clinic_id=clinic_id,
                    status=status,
                    request_payload={"note": f"{key}-{status}"},
                    request_hash=uuid.uuid4().hex,
                    attempt_count=0,
                )
                db.add(job)
                # Commit each enqueue on its own, the way a real request does.
                # created_at defaults to now(), which in PostgreSQL is
                # TRANSACTION time: rows inserted in one transaction share a
                # timestamp and then tie-break on a random uuid, which is an
                # artifact of batching and not how jobs actually arrive.
                db.commit()
                return job.id

            # The busy clinic already holds three slots and queued first.
            for _ in range(3):
                enqueue("busy", "running")
            busy_queued = [enqueue("busy", "queued") for _ in range(2)]
            # The quiet clinic arrives strictly later, with nothing running.
            quiet_queued = enqueue("quiet", "queued")
            yield {
                "busy_clinic": made["busy"][0],
                "quiet_clinic": made["quiet"][0],
                "busy_queued": busy_queued,
                "quiet_queued": quiet_queued,
            }
        finally:
            db.close()

    def test_the_later_quiet_clinic_is_dispatched_first(self, two_clinics):
        from app.features.plan_generation.jobs.worker import _queued_jobs

        order = [job_id for job_id, _ in _queued_jobs()]
        assert two_clinics["quiet_queued"] in order, "the quiet clinic's job is not queued"
        assert all(j in order for j in two_clinics["busy_queued"]), (
            "the backlogged clinic's jobs are not queued"
        )
        assert order.index(two_clinics["quiet_queued"]) < min(
            order.index(j) for j in two_clinics["busy_queued"]
        ), (
            "a clinic already running three jobs, which also enqueued first, was "
            "handed the next slot ahead of a clinic running none"
        )

    def test_arrival_order_still_decides_within_one_clinic(self, two_clinics):
        """Fair-share across tenants must not scramble a single tenant's own queue."""
        from app.features.plan_generation.jobs.worker import _queued_jobs

        order = [job_id for job_id, _ in _queued_jobs()]
        first, second = two_clinics["busy_queued"]
        assert order.index(first) < order.index(second), (
            "within one clinic the older job must still go first"
        )
