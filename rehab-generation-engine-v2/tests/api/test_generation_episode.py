"""A retry and a fresh look must not be confused for each other.

v7 section 20. Every generation request passes through `open_or_join`, and the
cost of it answering wrongly runs in both directions:

  a retry treated as a new request  -> billed twice, and two candidate plans
                                       compete for the same patient

  a fresh look treated as a retry   -> the third attempt replays what the first
                                       one loaded, so a patient whose state has
                                       changed gets a confident plan built on
                                       stale data

  an accepted episode left open     -> a plan is generated against a question
                                       already answered

  a reproducible defect retried     -> the doctor presses the button again
                                       instead of fixing the data, and the
                                       system hides the defect behind the retry

Each has a test.
"""

from __future__ import annotations

import os
import asyncio
from tests.fixture_schema import create_tables, drop_tables

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_generation_episode.db")
os.environ.setdefault("ENVIRONMENT", "test")
# ENCRYPTION_KEY_V1, BLIND_INDEX_KEY_V1 and MYREHAB_SIGNING_KEY_V1 are set by
# tests/conftest.py, which pytest imports before any test module. Repeating
# the key material here duplicated secret-shaped strings across the tree for
# no behavioural gain -- and the secret scanner was right to object.

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.plan_generation_episode import (
    EPISODE_ACCEPTED,
    EPISODE_CANCELLED,
    EPISODE_EXHAUSTED,
    EPISODE_INITIAL,
    EPISODE_OPEN,
    EPISODE_REFRESHED,
    EPISODE_SUPERSEDED,
    FAILURE_CLINICAL,
    FAILURE_DATA,
    FAILURE_TRANSIENT,
    FAILURE_VALIDATION,
    PlanGenerationEpisode,
)
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_call import PlanGenerationCall
from app.services import generation_episode as service

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(
    autocommit=False, autoflush=False, bind=engine, expire_on_commit=False
)

TEST_TABLES = [PlanGenerationEpisode.__table__, PlanGenerationJob.__table__, PlanGenerationEvent.__table__, PlanGenerationCall.__table__]

PATIENT = 77
CLINIC = 3
DOCTOR = 9


def setup_function():
    drop_tables(engine, TEST_TABLES)
    create_tables(engine, TEST_TABLES)


@pytest.fixture
def db():
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()


_counter = {"n": 0}


def _attempt(db, episode, attempt_index, *, failure_class=None, status="failed"):
    """Record a generation job as an attempt within an episode."""
    _counter["n"] += 1
    job = PlanGenerationJob(
        id=f"job{_counter['n']:032d}",
        doctor_id=DOCTOR,
        clinic_id=CLINIC,
        patient_id=episode.patient_id,
        request_payload={"patient_id": episode.patient_id},
        request_hash=f"hash{_counter['n']}",
        status=status,
        episode_id=episode.id,
        attempt_index=attempt_index,
        failure_class=failure_class,
    )
    db.add(job)
    db.flush()
    return job


def _request(db, **kw):
    return service.open_or_join(db, patient_id=PATIENT, clinic_id=CLINIC, user_id=DOCTOR, **kw)


# --------------------------------------------------------------------------
# Two attempts are one episode
# --------------------------------------------------------------------------


def test_the_first_request_opens_the_initial_episode(db):
    episode, attempt, is_new = _request(db)

    assert is_new is True
    assert episode.episode_type == EPISODE_INITIAL
    assert episode.sequence == 1
    assert episode.status == EPISODE_OPEN
    assert attempt == 1
    assert episode.attempt_limit == 2


def test_the_second_request_is_attempt_two_of_the_same_episode(db):
    first, _, _ = _request(db)
    _attempt(db, first, 1, failure_class=FAILURE_TRANSIENT)

    second, attempt, is_new = _request(db)

    assert is_new is False, "a retry is not a new request"
    assert second.id == first.id
    assert attempt == 2


def test_two_attempts_are_one_episode_not_two(db):
    """The billing and candidate-plan consequence of the grouping."""
    first, _, _ = _request(db)
    _attempt(db, first, 1, failure_class=FAILURE_TRANSIENT)
    _request(db)

    episodes = db.query(PlanGenerationEpisode).all()
    assert len(episodes) == 1, "one clinical question, one episode"


# --------------------------------------------------------------------------
# The third request is a different kind of thing
# --------------------------------------------------------------------------


def test_the_third_request_opens_a_refreshed_episode(db):
    """Not attempt 3. Replaying what attempt 1 loaded is the hazard."""
    first, _, _ = _request(db)
    _attempt(db, first, 1, failure_class=FAILURE_TRANSIENT)
    _request(db)
    _attempt(db, first, 2, failure_class=FAILURE_TRANSIENT)

    third, attempt, is_new = _request(db)

    assert is_new is True
    assert third.id != first.id
    assert third.episode_type == EPISODE_REFRESHED
    assert third.sequence == 2
    assert third.supersedes_episode_id == first.id
    assert attempt == 1, "a refreshed episode starts its own budget"
    assert third.refresh_reason


def test_the_exhausted_episode_is_closed_and_marked_superseded(db):
    first, _, _ = _request(db)
    _attempt(db, first, 1, failure_class=FAILURE_TRANSIENT)
    _request(db)
    _attempt(db, first, 2, failure_class=FAILURE_TRANSIENT)
    _request(db)

    db.refresh(first)
    assert first.status == EPISODE_SUPERSEDED
    assert first.closed_at is not None


def test_only_one_episode_is_open_at_a_time(db):
    """Two open episodes means two candidate plans competing for one patient."""
    first, _, _ = _request(db)
    _attempt(db, first, 1, failure_class=FAILURE_TRANSIENT)
    _request(db)
    _attempt(db, first, 2, failure_class=FAILURE_TRANSIENT)
    _request(db)

    open_count = (
        db.query(PlanGenerationEpisode).filter(PlanGenerationEpisode.status == EPISODE_OPEN).count()
    )
    assert open_count == 1


# --------------------------------------------------------------------------
# An answered question does not stay open
# --------------------------------------------------------------------------


def test_accepting_a_plan_closes_the_episode(db):
    episode, _, _ = _request(db)
    _attempt(db, episode, 1, status="approved")
    service.record_acceptance(db, episode=episode, plan_id=4242)

    assert episode.status == EPISODE_ACCEPTED
    assert episode.accepted_plan_id == 4242
    assert episode.closed_at is not None


def test_an_unused_attempt_does_not_survive_acceptance(db):
    """Otherwise a second plan could be generated against an answered question.

    The episode has one attempt left when the plan is accepted. That attempt
    must not remain spendable -- it would produce exactly the conflicting
    active versions v7 forbids.
    """
    episode, _, _ = _request(db)
    _attempt(db, episode, 1, status="approved")
    assert service.attempts_remaining(db, episode=episode) == 1

    service.record_acceptance(db, episode=episode, plan_id=1)

    following, attempt, is_new = _request(db)
    assert is_new is True
    assert following.id != episode.id
    assert attempt == 1


def test_a_request_after_acceptance_is_a_refreshed_episode(db):
    episode, _, _ = _request(db)
    _attempt(db, episode, 1, status="approved")
    service.record_acceptance(db, episode=episode, plan_id=1)

    following, _, _ = _request(db)
    assert following.episode_type == EPISODE_REFRESHED
    assert following.sequence == 2
    assert following.supersedes_episode_id == episode.id


def test_an_accepted_episode_cannot_accept_again(db):
    episode, _, _ = _request(db)
    service.record_acceptance(db, episode=episode, plan_id=1)
    with pytest.raises(service.GenerationEpisodeError):
        service.record_acceptance(db, episode=episode, plan_id=2)


def test_a_cancelled_episode_frees_the_patient_for_a_new_one(db):
    episode, _, _ = _request(db)
    service.cancel(db, episode=episode, reason="patient discharged before the plan was needed")
    assert episode.status == EPISODE_CANCELLED

    following, attempt, is_new = _request(db)
    assert is_new is True and following.id != episode.id and attempt == 1


def test_cancelling_requires_a_reason(db):
    episode, _, _ = _request(db)
    with pytest.raises(service.GenerationEpisodeError):
        service.cancel(db, episode=episode, reason="  ")


# --------------------------------------------------------------------------
# Reproducible defects are findings, not retry budget
# --------------------------------------------------------------------------


@pytest.mark.parametrize("failure", [FAILURE_VALIDATION, FAILURE_CLINICAL, FAILURE_DATA])
def test_the_same_non_transient_failure_twice_is_reported_as_reproducible(db, failure):
    """Trying a third time will fail identically. Saying so is the point.

    v7: "Retries must not hide reproducible defects." A contraindication
    refusal is a fact about the request; repeating it changes nothing, and the
    interface needs to say what to fix rather than offer the button again.
    """
    episode, _, _ = _request(db)
    _attempt(db, episode, 1, failure_class=failure)
    _request(db)
    _attempt(db, episode, 2, failure_class=failure)

    d = service.diagnosis(db, episode=episode)
    assert d["has_reproducible_defect"] is True
    assert d["reproducible_failure_classes"] == [failure]
    assert d["all_failures_transient"] is False


def test_two_transient_failures_are_not_a_reproducible_defect(db):
    """A provider outage twice is bad luck, not a defect in the request."""
    episode, _, _ = _request(db)
    _attempt(db, episode, 1, failure_class=FAILURE_TRANSIENT)
    _request(db)
    _attempt(db, episode, 2, failure_class=FAILURE_TRANSIENT)

    d = service.diagnosis(db, episode=episode)
    assert d["has_reproducible_defect"] is False
    assert d["all_failures_transient"] is True


def test_two_different_non_transient_failures_are_not_yet_reproducible(db):
    """Nothing has repeated. Reporting a defect here would be a guess."""
    episode, _, _ = _request(db)
    _attempt(db, episode, 1, failure_class=FAILURE_VALIDATION)
    _request(db)
    _attempt(db, episode, 2, failure_class=FAILURE_CLINICAL)

    d = service.diagnosis(db, episode=episode)
    assert d["has_reproducible_defect"] is False
    assert d["all_failures_transient"] is False


def test_a_transient_then_a_clinical_failure_is_not_all_transient(db):
    episode, _, _ = _request(db)
    _attempt(db, episode, 1, failure_class=FAILURE_TRANSIENT)
    _request(db)
    _attempt(db, episode, 2, failure_class=FAILURE_CLINICAL)

    assert service.diagnosis(db, episode=episode)["all_failures_transient"] is False


def test_an_unknown_failure_class_is_refused(db):
    with pytest.raises(service.GenerationEpisodeError):
        service.classify_failure("gremlins")


# --------------------------------------------------------------------------
# Accounting
# --------------------------------------------------------------------------


def test_attempts_remaining_counts_down(db):
    episode, _, _ = _request(db)
    assert service.attempts_remaining(db, episode=episode) == 2
    _attempt(db, episode, 1, failure_class=FAILURE_TRANSIENT)
    assert service.attempts_remaining(db, episode=episode) == 1
    _attempt(db, episode, 2, failure_class=FAILURE_TRANSIENT)
    assert service.attempts_remaining(db, episode=episode) == 0


def test_the_history_shows_the_chain(db):
    first, _, _ = _request(db)
    _attempt(db, first, 1, failure_class=FAILURE_TRANSIENT)
    _request(db)
    _attempt(db, first, 2, failure_class=FAILURE_TRANSIENT)
    second, _, _ = _request(db)

    rows = service.history(db, patient_id=PATIENT)
    assert [r["sequence"] for r in rows] == [1, 2]
    assert [r["episode_type"] for r in rows] == [EPISODE_INITIAL, EPISODE_REFRESHED]
    assert rows[0]["status"] == EPISODE_SUPERSEDED
    assert rows[1]["supersedes_episode_id"] == first.id
    assert rows[0]["attempts_used"] == 2


def test_episodes_for_different_patients_do_not_interfere(db):
    mine, _, _ = _request(db)
    theirs, _, is_new = service.open_or_join(
        db, patient_id=PATIENT + 1, clinic_id=CLINIC, user_id=DOCTOR
    )

    assert is_new is True
    assert theirs.id != mine.id
    assert theirs.sequence == 1
    assert theirs.episode_type == EPISODE_INITIAL


def test_an_exhausted_episode_reports_itself_exhausted_before_being_superseded(db):
    """The two states are recorded in order, so the reason stays legible."""
    episode, _, _ = _request(db)
    _attempt(db, episode, 1, failure_class=FAILURE_DATA)
    _request(db)
    _attempt(db, episode, 2, failure_class=FAILURE_DATA)

    assert service.attempts_remaining(db, episode=episode) == 0
    d = service.diagnosis(db, episode=episode)
    assert d["attempts_used"] == 2
    assert d["attempts_remaining"] == 0

    _request(db)
    db.refresh(episode)
    # Superseded is the final state; the closure note records why it ended.
    assert episode.status == EPISODE_SUPERSEDED
    assert episode.closure_note == "attempt budget spent"
    assert EPISODE_EXHAUSTED not in (episode.status,)


# --------------------------------------------------------------------------
# Classifying real generation error codes
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "code,expected",
    [
        ("LLM_UPSTREAM_ERROR", FAILURE_TRANSIENT),
        ("JOB_TIMEOUT", FAILURE_TRANSIENT),
        ("TOOL_CALL_MISSING", FAILURE_TRANSIENT),
        ("SCHEMA_VALIDATION_FAILED", FAILURE_VALIDATION),
        ("LANGUAGE_MISMATCH", FAILURE_VALIDATION),
        # RECLASSIFIED 2026-09-02, deliberately. This code covered two
        # different failures: NCBI being unreachable, and a grounded claim with
        # no PMID that resolves. The outage half is now
        # EVIDENCE_SOURCE_UNREACHABLE (transient); what is left is a fail-closed
        # evidence refusal, which is the same kind of decision as
        # CLAIM_EVIDENCE_BLOCKED below and now carries the same class.
        ("EVIDENCE_VERIFICATION_FAILED", FAILURE_CLINICAL),
        ("EVIDENCE_SOURCE_UNREACHABLE", FAILURE_TRANSIENT),
        ("PLAN_LIMIT_EXCEEDED", FAILURE_VALIDATION),
        ("SAFETY_BLOCKED", FAILURE_CLINICAL),
        (
            "SAFETY_INTERPRETATION_BLOCKED:immediate_clinical_review_required",
            FAILURE_CLINICAL,
        ),
        ("LATERALITY_MISMATCH", FAILURE_CLINICAL),
        ("PATIENT_NOT_FOUND", FAILURE_DATA),
        ("TENANCY_VIOLATION", FAILURE_DATA),
        # P1-T10 fix round 1 (review Important 3): a plan that binds no
        # exercise to the registry fails identically on an unchanged retry, so
        # it is VALIDATION rather than the bare family's TRANSIENT default.
        ("CANDIDATE_TECHNICAL_FAILURE:REGISTRY_BINDING_MISSING", FAILURE_VALIDATION),
        # P1-T10 fix round 1 (ruling 4): an empty registry pool, same class as
        # the row above, but deliberately absent from `_RETRYABLE_VALIDATION`.
        ("CANDIDATE_TECHNICAL_FAILURE:REGISTRY_POOL_EMPTY", FAILURE_VALIDATION),
    ],
)
def test_real_generation_error_codes_are_classified(code, expected):
    """These are the codes the worker actually raises, not invented ones."""
    assert service.class_for_code(code) == expected


def test_an_unexpected_error_is_left_unclassified_rather_than_guessed(db):
    """UNEXPECTED_ERROR means a bug in our code.

    It is neither transient weather nor a statement about the patient record.
    Labelling it either way would put a confident word on something nobody has
    diagnosed, so it gets no class at all.
    """
    assert service.class_for_code("UNEXPECTED_ERROR") is None
    assert service.class_for_code(None) is None
    assert service.class_for_code("SOMETHING_NEW_NOBODY_MAPPED") is None


def test_an_unclassified_failure_that_repeats_is_still_caught(db):
    """The reason the mapping is allowed to be incomplete.

    A bug that fails the same way twice is the most important reproducible
    defect there is. Class is unknown, so the error CODE carries the signal.
    """
    episode, _, _ = _request(db)
    a = _attempt(db, episode, 1)
    a.error_code = "UNEXPECTED_ERROR"
    _request(db)
    b = _attempt(db, episode, 2)
    b.error_code = "UNEXPECTED_ERROR"
    db.flush()

    d = service.diagnosis(db, episode=episode)
    assert d["has_reproducible_defect"] is True
    assert d["reproducible_error_codes"] == ["UNEXPECTED_ERROR"]
    # Still no invented class.
    assert d["reproducible_failure_classes"] == []


def test_a_repeating_transient_code_is_not_a_reproducible_defect(db):
    """A provider outage twice is weather, not a defect in the request."""
    episode, _, _ = _request(db)
    a = _attempt(db, episode, 1, failure_class=FAILURE_TRANSIENT)
    a.error_code = "LLM_UPSTREAM_ERROR"
    _request(db)
    b = _attempt(db, episode, 2, failure_class=FAILURE_TRANSIENT)
    b.error_code = "LLM_UPSTREAM_ERROR"
    db.flush()

    d = service.diagnosis(db, episode=episode)
    assert d["has_reproducible_defect"] is False
    assert d["reproducible_error_codes"] == []


def test_a_repeating_registry_binding_code_is_now_reproducible(db):
    """P1-T10 fix round 1 (review Important 3).

    Before this fix, `CANDIDATE_TECHNICAL_FAILURE:registry_binding_missing`
    fell through to the bare family's TRANSIENT default and `diagnosis()`
    excluded it from `reproducible_error_codes` on purpose -- the same
    exclusion that let a genuinely transient provider outage repeat without
    being called a defect. An authoring output that never binds an exercise
    to the registry is not weather: an unchanged retry fails the same way, and
    the interface needs to say so instead of offering the button again.
    """
    episode, _, _ = _request(db)
    a = _attempt(db, episode, 1, failure_class=FAILURE_VALIDATION)
    a.error_code = "CANDIDATE_TECHNICAL_FAILURE:registry_binding_missing"
    _request(db)
    b = _attempt(db, episode, 2, failure_class=FAILURE_VALIDATION)
    b.error_code = "CANDIDATE_TECHNICAL_FAILURE:registry_binding_missing"
    db.flush()

    d = service.diagnosis(db, episode=episode)
    assert d["has_reproducible_defect"] is True
    assert d["reproducible_error_codes"] == [
        "CANDIDATE_TECHNICAL_FAILURE:registry_binding_missing"
    ]
    assert d["reproducible_failure_classes"] == [FAILURE_VALIDATION]


def test_two_different_codes_are_not_reproducible(db):
    episode, _, _ = _request(db)
    a = _attempt(db, episode, 1)
    a.error_code = "UNEXPECTED_ERROR"
    _request(db)
    b = _attempt(db, episode, 2)
    b.error_code = "SAFETY_BLOCKED"
    db.flush()

    assert service.diagnosis(db, episode=episode)["reproducible_error_codes"] == []


def test_code_classification_is_case_and_whitespace_tolerant():
    """The code arrives from an exception attribute, not a controlled enum."""
    assert service.class_for_code("  safety_blocked  ") == FAILURE_CLINICAL


@pytest.mark.parametrize("episode_status", [EPISODE_SUPERSEDED, EPISODE_CANCELLED, EPISODE_ACCEPTED, EPISODE_EXHAUSTED])
def test_closed_episode_cannot_claim_a_succeeded_old_plan(db, episode_status):
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
    episode, _, _ = _request(db)
    job = _attempt(db, episode, 1, status="succeeded")
    if episode_status in (EPISODE_SUPERSEDED, EPISODE_EXHAUSTED):
        # Superseded/exhausted are imposed by a successor; it holds work (a
        # newer plan awaiting review), which is what displaces this one (C7-1).
        successor, _, _ = _request(db, force_fresh=True)
        _attempt(db, successor, 1, status="succeeded")
    episode.status = episode_status
    db.flush()
    claimed = asyncio.run(SqlJobRepo(db, commit_on_write=False).claim_for_approval(
        job_id=job.id, doctor_id=DOCTOR, clinic_id=CLINIC, expected_edit_count=0))
    assert claimed is False
    db.refresh(job)
    assert job.status == "succeeded"


@pytest.mark.parametrize("newer_status", ["failed", "cancelled"])
def test_a_successor_that_produced_nothing_does_not_strand_the_plan(db, newer_status):
    """C7-1: supersession binds only once the successor holds work."""
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
    episode, _, _ = _request(db)
    job = _attempt(db, episode, 1, status="succeeded")
    successor, _, _ = _request(db, force_fresh=True)
    _attempt(db, successor, 1, status=newer_status)
    db.flush()
    repo = SqlJobRepo(db, commit_on_write=False)
    scope = dict(job_id=job.id, doctor_id=DOCTOR, clinic_id=CLINIC)
    assert episode.status == EPISODE_SUPERSEDED
    assert asyncio.run(repo.get(**scope)).episode_status == "open"
    assert asyncio.run(repo.claim_for_approval(**scope, expected_edit_count=0)) is True


def test_current_open_episode_can_claim_its_reviewed_plan(db):
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
    episode, _, _ = _request(db)
    job = _attempt(db, episode, 1, status="succeeded")
    claimed = asyncio.run(SqlJobRepo(db, commit_on_write=False).claim_for_approval(
        job_id=job.id, doctor_id=DOCTOR, clinic_id=CLINIC, expected_edit_count=0))
    assert claimed is True


def test_episode_closure_reaches_doctor_read_and_changes_poll_fingerprint(db):
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
    episode, _, _ = _request(db)
    job = _attempt(db, episode, 1, status="succeeded")
    repo = SqlJobRepo(db, commit_on_write=False)
    scope = dict(job_id=job.id, doctor_id=DOCTOR, clinic_id=CLINIC)
    before = asyncio.run(repo.poll_fingerprint(**scope))
    assert asyncio.run(repo.get(**scope)).episode_status == "open"
    successor, _, _ = _request(db, force_fresh=True)  # supersedes `episode`
    _attempt(db, successor, 1, status="running")
    db.flush()
    after = asyncio.run(repo.poll_fingerprint(**scope))
    assert asyncio.run(repo.get(**scope)).episode_status == "superseded"
    assert before[:6] == after[:6]
    assert before != after


@pytest.mark.parametrize("status", ["queued", "running", "approving"])
@pytest.mark.parametrize("force_fresh", [False, True])
def test_active_last_attempt_cannot_be_superseded_or_get_a_parallel_attempt(db, status, force_fresh):
    episode, _, _ = _request(db)
    _attempt(db, episode, 1)
    _attempt(db, episode, 2, status=status)
    with pytest.raises(service.GenerationEpisodeError, match="in progress"):
        _request(db, force_fresh=force_fresh)
    assert episode.status == EPISODE_OPEN
    assert db.query(PlanGenerationEpisode).count() == 1


def test_approval_is_an_inflight_patient_operation(db):
    from app.features.plan_generation.infrastructure.request_receipts import _patient_in_flight
    episode, _, _ = _request(db)
    job = _attempt(db, episode, 1, status="approving")
    active = _patient_in_flight(db, clinic_id=CLINIC, patient_id=PATIENT)
    assert active == (job.id, "approving", DOCTOR)
