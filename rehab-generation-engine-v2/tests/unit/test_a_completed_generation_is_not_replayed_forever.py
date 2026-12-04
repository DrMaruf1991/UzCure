"""A doctor re-generating a case must get a NEW generation, not an old plan.

PROVEN ON PRODUCTION 2026-09-01, api 8866a04 / web 9f2e1b3a. The four-language
gate submitted a geriatric MSK case in Uzbek and the API answered 202 with
`ac4512ba0a5c4dffa9aa41fd8be0bba0` -- byte-identical to the job id returned by
the PREVIOUS run of the same corpus, hours earlier, on build 7b29014. The job
polled `succeeded` on the first tick, 10 seconds in. No generation ran. The leg
reported a pass for a build it had never exercised.

ROOT, in two halves that are each individually reasonable:

  * the client key is a CONTENT hash -- `requestKey()` in doctor-plans-gate.tsx
    is FNV-1a over {patient_id, case_history_text, output_language}, so the same
    case keys identically forever, by design, to collapse a double click;
  * `_find_job_by_hash` matched `succeeded` with NO age bound.

Together they mean a case that has EVER generated successfully can never be
generated again by that doctor. Generate returns 202, the UI shows a plan, and
that plan was authored on an older build, against older retrieved evidence and
an older exercise registry, possibly before a clinical correction. Nothing on
screen distinguishes it from a fresh one. The enqueue path's own comment states
the opposite intent -- "Terminal jobs are excluded, so a deliberate
re-generation after completion still creates one" -- which held for the
unconditional guard and was defeated by the header path.

The fix bounds replay of a COMPLETED job to `_SUCCEEDED_REPLAY_WINDOW`, which
keeps the case the replay exists for (the 202 was lost in flight and the client
retries as the job finishes) and drops the case it never covered. In-flight
statuses stay unbounded: a queued or running job IS the current attempt however
long it has been going.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.db.database import SessionLocal, engine
from app.features.plan_generation.api.routes import (
    _SUCCEEDED_REPLAY_WINDOW,
    _find_inflight_job_by_hash,
    _find_job_by_hash,
)
from app.models.plan_generation_job import PlanGenerationJob
from tests._reference_rows import seed
from tests.fixture_schema import create_tables

_DID = 5150
_CID = 1
_HASH = "content-hash-of-one-uzbek-geriatric-msk-case"


@pytest.fixture
def db():
    from app.models.plan_generation_event import PlanGenerationEvent

    create_tables(
        engine,
        [PlanGenerationJob.__table__, PlanGenerationEvent.__table__],
    )
    s = SessionLocal()
    seed(s, clinics=[_CID], users=[_DID])
    s.query(PlanGenerationJob).filter(PlanGenerationJob.doctor_id == _DID).delete()
    s.commit()
    try:
        yield s
    finally:
        s.rollback()
        s.query(PlanGenerationJob).filter(PlanGenerationJob.doctor_id == _DID).delete()
        s.commit()
        s.close()


def _seed(db, job_id: str, status: str, age: timedelta) -> str:
    db.add(
        PlanGenerationJob(
            id=job_id,
            doctor_id=_DID,
            clinic_id=_CID,
            status=status,
            request_payload={"patient_id": 179, "output_language": "uz"},
            request_hash=_HASH,
            created_at=datetime.now(timezone.utc) - age,
        )
    )
    db.commit()
    return job_id


def _replay(db) -> str | None:
    return asyncio.run(
        _find_job_by_hash(db, doctor_id=_DID, clinic_id=_CID, request_hash=_HASH)
    )


def _inflight(db) -> str | None:
    return asyncio.run(
        _find_inflight_job_by_hash(db, doctor_id=_DID, clinic_id=_CID, request_hash=_HASH)
    )


def test_the_exact_production_replay_no_longer_happens(db):
    """The UZ leg's job, aged past the window, must not be handed back."""
    _seed(db, "ac4512ba0a5c4dffa9aa41fd8be0bba0", "succeeded", timedelta(hours=6))
    assert _replay(db) is None, (
        "a generation that succeeded six hours ago was replayed to a doctor who "
        "pressed Generate again -- they would be shown a stale plan and told "
        "nothing"
    )


def test_a_lost_202_still_replays_inside_the_window(db):
    """The case the replay exists for is preserved."""
    jid = _seed(db, "recently-finished", "succeeded", timedelta(seconds=30))
    assert _replay(db) == jid, (
        "a client retrying because it never saw the 202 must get the job that "
        "already ran, not a second paid generation for the same request"
    )


def test_the_boundary_is_the_window_and_not_something_else(db):
    """Pin the actual boundary, so the window cannot silently become infinite."""
    _seed(db, "just-outside", "succeeded", _SUCCEEDED_REPLAY_WINDOW + timedelta(minutes=1))
    assert _replay(db) is None
    db.query(PlanGenerationJob).filter(PlanGenerationJob.doctor_id == _DID).delete()
    db.commit()
    jid = _seed(db, "just-inside", "succeeded", _SUCCEEDED_REPLAY_WINDOW - timedelta(minutes=1))
    assert _replay(db) == jid


@pytest.mark.parametrize("status", ["queued", "running"])
def test_an_in_flight_job_is_never_aged_out(db, status):
    """A slow generation is still THE current attempt.

    Age-bounding these would start a second full generation -- and a second
    bill -- for a doctor whose first one is simply taking a long time, which is
    the exact double-billing the dedup was written to prevent.
    """
    jid = _seed(db, f"still-{status}", status, timedelta(hours=9))
    assert _replay(db) == jid
    assert _inflight(db) == jid


def test_a_dead_job_is_never_replayed(db):
    """Failed and cancelled jobs stay excluded: a retry must be free to run."""
    for status in ("failed", "cancelled"):
        db.query(PlanGenerationJob).filter(PlanGenerationJob.doctor_id == _DID).delete()
        db.commit()
        _seed(db, f"dead-{status}", status, timedelta(seconds=5))
        assert _replay(db) is None
        assert _inflight(db) is None


def test_the_unconditional_guard_never_returns_a_completed_job(db):
    """The two lookups must keep disagreeing about `succeeded` on purpose."""
    _seed(db, "finished-seconds-ago", "succeeded", timedelta(seconds=5))
    assert _inflight(db) is None, (
        "the unconditional enqueue dedup must never block a re-generation; only "
        "the Idempotency-Key path may replay a completed job, and only briefly"
    )


def test_the_api_already_gave_the_client_what_it_needed(db):
    """`created_at` was on the status response the whole time.

    Recorded so the harness fault is not mistaken for a product one: the driver
    could have compared the job's creation time to its own submit time on the
    first poll and caught the replay instantly. It looked only at `status`, so
    "succeeded on the first poll" read as a pass. The gap was in the monitor,
    not in the API.
    """
    from app.features.plan_generation.api.schemas import JobStatusResponse

    for promised in ("created_at", "started_at", "completed_at"):
        assert promised in JobStatusResponse.model_fields


def test_the_context_resolution_path_no_longer_exists(db):
    """The second call site is gone rather than bounded.

    `resolve_clinical_context` created a successor generation from a fourth
    Doctor screen; the owner's live tests of 2026-09-05 paid for a second full
    three-call run through it. POST /plans/jobs is the only route that
    launches a generation, and it is the one the replay window guards.
    """
    from app.features.plan_generation.api import routes

    assert not hasattr(routes, "resolve_clinical_context")
    assert not any(
        getattr(route, "path", "").endswith("/resolve-context") for route in routes.router.routes
    )


def test_both_replay_paths_use_one_window(db):
    """Two windows would drift; there must be a single constant."""
    import inspect

    from app.features.plan_generation.api import routes

    src = inspect.getsource(routes)
    assert src.count("_SUCCEEDED_REPLAY_WINDOW = timedelta") == 1
    assert src.count("_SUCCEEDED_REPLAY_WINDOW") >= 3


def test_the_window_is_measured_from_completion_not_creation(db):
    """A 4-15 minute generation would otherwise be outside its own window at the
    instant it succeeded -- unprotecting exactly the expensive runs."""
    import inspect

    from app.features.plan_generation.api import routes

    src = inspect.getsource(routes._find_job_by_hash_in_statuses)
    assert "completed_at" in src and "coalesce" in src.lower()
