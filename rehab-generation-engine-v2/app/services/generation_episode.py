"""Deciding whether a generation request is a retry or a fresh look (v7 20).

One function carries almost all of this module's weight: `open_or_join`. Every
generation request goes through it, and it answers the only question that
matters at that moment — is this the same clinical question being attempted
again, or a new one?

    same question, budget left   -> join the open episode as attempt 2
    same question, budget spent  -> the episode is exhausted; open a REFRESHED
                                    one that reloads patient state
    question already answered    -> a new episode; an accepted plan closes the
                                    old one rather than extending it

Getting this wrong in either direction is expensive. Treat a retry as a new
request and the doctor is billed twice and gets two competing candidate plans.
Treat a fresh look as a retry and the third attempt replays whatever the first
one loaded, which may describe a patient who has since changed.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models.plan_generation_episode import (
    CLOSED_STATUSES,
    DEFAULT_ATTEMPT_LIMIT,
    EPISODE_ACCEPTED,
    EPISODE_CANCELLED,
    EPISODE_EXHAUSTED,
    EPISODE_INITIAL,
    EPISODE_OPEN,
    EPISODE_REFRESHED,
    EPISODE_SUPERSEDED,
    FAILURE_CLASSES,
    FAILURE_CLINICAL,
    FAILURE_DATA,
    FAILURE_TRANSIENT,
    FAILURE_VALIDATION,
    NON_TRANSIENT_FAILURES,
    PlanGenerationEpisode,
)
from app.models.plan_generation_job import ACTIVE_JOB_STATUSES, PlanGenerationJob

logger = logging.getLogger(__name__)

# Approval owns the same patient episode until its transaction completes. One
# tuple with the database's partial UNIQUE indexes (models/plan_generation_job).
ACTIVE_EPISODE_JOB_STATUSES = ACTIVE_JOB_STATUSES


class GenerationEpisodeError(ValueError):
    """A refused episode operation."""


class GenerationEpisodeInFlight(GenerationEpisodeError):
    """Admission must reconnect to the active job instead of creating another."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def attempts(db: Session, *, episode: PlanGenerationEpisode) -> list[PlanGenerationJob]:
    """Every attempt made in this episode, oldest first."""
    return (
        db.query(PlanGenerationJob)
        .filter(PlanGenerationJob.episode_id == episode.id)
        .order_by(PlanGenerationJob.attempt_index.asc())
        .all()
    )


def attempts_used(db: Session, *, episode: PlanGenerationEpisode) -> int:
    return db.query(PlanGenerationJob).filter(PlanGenerationJob.episode_id == episode.id).count()


def attempts_remaining(db: Session, *, episode: PlanGenerationEpisode) -> int:
    return max(
        0, (episode.attempt_limit or DEFAULT_ATTEMPT_LIMIT) - attempts_used(db, episode=episode)
    )


def current_episode(db: Session, *, patient_id: int) -> PlanGenerationEpisode | None:
    """The open episode for this patient, if there is one.

    There is at most one. A patient with two open episodes has two competing
    candidate plans in flight, which is the "conflicting active versions" v7
    forbids.
    """
    return (
        db.query(PlanGenerationEpisode)
        .filter(
            PlanGenerationEpisode.patient_id == patient_id,
            PlanGenerationEpisode.status == EPISODE_OPEN,
        )
        .order_by(PlanGenerationEpisode.sequence.desc())
        .first()
    )


# How far back the diagnosis walks the supersedes chain. Bounded so a long
# history cannot turn one diagnosis into an unbounded query, and so a cycle
# (which the id set already prevents) can never spin.
_DIAGNOSIS_CHAIN_DEPTH = 8

# Namespace for the per-patient advisory lock. Any distinct constant works; it
# is fixed here so every caller in the process family takes the same lock.
_EPISODE_LOCK_NAMESPACE = 823_014


def _lock_patient_for_episode(db: Session, *, patient_id: int) -> None:
    """Serialise this patient's episode decision for the current transaction.

    PostgreSQL only: `pg_advisory_xact_lock` is released automatically when the
    transaction ends, so no path can leak it. Other dialects (the hermetic
    SQLite suite) are single-writer already and skip it - stated, not silently
    assumed.
    """
    from sqlalchemy import text

    if db.bind is None or db.bind.dialect.name != "postgresql":
        return
    db.execute(
        text("SELECT pg_advisory_xact_lock(:ns, :pid)"),
        {"ns": _EPISODE_LOCK_NAMESPACE, "pid": int(patient_id)},
    )


def _next_sequence(db: Session, *, patient_id: int) -> int:
    highest = (
        db.query(PlanGenerationEpisode.sequence)
        .filter(PlanGenerationEpisode.patient_id == patient_id)
        .order_by(PlanGenerationEpisode.sequence.desc())
        .first()
    )
    return (highest[0] + 1) if highest else 1


def open_or_join(
    db: Session,
    *,
    patient_id: int,
    clinic_id: int,
    user_id: int,
    refresh_reason: str | None = None,
    force_fresh: bool = False,
) -> tuple[PlanGenerationEpisode, int, bool]:
    """Place a generation request in the right episode.

    Returns (episode, attempt_index, opened_new_episode).

    `attempt_index` is 1-based within the episode, so the second attempt at one
    clinical question is attempt 2 of episode 1 — not a job that happens to be
    the second row for this patient.
    """
    # ONE PATIENT'S EPISODE DECISION IS MADE ONCE AT A TIME.
    #
    # Everything below reads (open episode, attempts used, highest sequence)
    # and then writes a row derived from those reads. With two gunicorn workers
    # - production runs at least two - two submissions for one patient
    # interleave: both read "attempt 1 of 2 used", both return attempt 2, and a
    # 2-attempt episode accepts three paid generations (probe A, audit H2-1.1).
    # On a patient's FIRST submission both compute sequence 1, one hits the
    # unique constraint, and the doctor is told "referenced record is missing
    # ... this is not a duplicate submission" - a false diagnosis.
    #
    # A transaction-scoped advisory lock keyed on the patient makes the
    # read-then-write atomic without holding a row lock across the LLM call.
    # It is released with the transaction, on commit or rollback alike.
    _lock_patient_for_episode(db, patient_id=patient_id)

    open_ep = current_episode(db, patient_id=patient_id)

    if open_ep is not None:
        # A new explicit submission after a terminal job is a new episode.
        # Transport retries are already durably replayed before reaching here.
        # Never supersede an episode while one of its jobs is still executing.
        has_active_job = bool(
            db.query(PlanGenerationJob.id)
            .filter(
                PlanGenerationJob.episode_id == open_ep.id,
                PlanGenerationJob.status.in_(ACTIVE_EPISODE_JOB_STATUSES),
            )
            .first()
        )
        if has_active_job:
            # Admission joins the existing job before reaching this function.
            # Guard direct callers too, including an exhausted last attempt.
            raise GenerationEpisodeInFlight("A patient generation or approval is in progress")
        explicit_refresh = force_fresh
        if not explicit_refresh and attempts_remaining(db, episode=open_ep) > 0:
            return open_ep, attempts_used(db, episode=open_ep) + 1, False

        # Budget spent. The next request is a fresh look, not a third try:
        # replaying what the first attempt loaded is how a stale patient state
        # becomes a confident plan.
        # Two truths, both durable: the FINAL state is `superseded` (a successor
        # exists and owns the clinical question now), and the REASON it ended is
        # `closure_note="attempt budget spent"`. Audit H2-1.2 read the transient
        # `exhausted` write as a defect ("no episode ever stores exhausted"); it
        # is not - a dashboard asks the closure note, and making `exhausted`
        # terminal would contradict the successor link. Tested both ways in
        # tests/api/test_generation_episode.py.
        closure_note = (
            "new explicit submission intent" if explicit_refresh else "attempt budget spent"
        )
        _close(db, episode=open_ep, status=EPISODE_EXHAUSTED, note=closure_note)
        successor = _open(
            db,
            patient_id=patient_id,
            clinic_id=clinic_id,
            user_id=user_id,
            episode_type=EPISODE_REFRESHED,
            supersedes=open_ep,
            refresh_reason=refresh_reason
            or (
                "new explicit submission intent"
                if explicit_refresh
                else "previous episode exhausted its attempts"
            ),
        )
        open_ep.status = EPISODE_SUPERSEDED
        db.flush()
        logger.info(
            "generation_episode_refreshed patient_id=%s superseded=%s new=%s",
            patient_id,
            open_ep.id,
            successor.id,
        )
        return successor, 1, True

    # Nothing open. The first episode ever for this patient is the INITIAL one;
    # anything after an accepted or abandoned episode is a fresh look.
    sequence = _next_sequence(db, patient_id=patient_id)
    previous = (
        db.query(PlanGenerationEpisode)
        .filter(PlanGenerationEpisode.patient_id == patient_id)
        .order_by(PlanGenerationEpisode.sequence.desc())
        .first()
    )
    episode = _open(
        db,
        patient_id=patient_id,
        clinic_id=clinic_id,
        user_id=user_id,
        episode_type=EPISODE_INITIAL if sequence == 1 else EPISODE_REFRESHED,
        supersedes=previous,
        refresh_reason=refresh_reason,
        sequence=sequence,
    )
    return episode, 1, True


def _open(
    db: Session,
    *,
    patient_id: int,
    clinic_id: int,
    user_id: int,
    episode_type: str,
    supersedes: PlanGenerationEpisode | None = None,
    refresh_reason: str | None = None,
    sequence: int | None = None,
) -> PlanGenerationEpisode:
    episode = PlanGenerationEpisode(
        patient_id=patient_id,
        clinic_id=clinic_id,
        opened_by_user_id=user_id,
        episode_type=episode_type,
        sequence=sequence if sequence is not None else _next_sequence(db, patient_id=patient_id),
        status=EPISODE_OPEN,
        attempt_limit=DEFAULT_ATTEMPT_LIMIT,
        supersedes_episode_id=supersedes.id if supersedes is not None else None,
        refresh_reason=refresh_reason,
    )
    db.add(episode)
    db.flush()
    return episode


def _close(
    db: Session, *, episode: PlanGenerationEpisode, status: str, note: str | None = None
) -> None:
    episode.status = status
    episode.closed_at = _now()
    episode.closure_note = note
    db.flush()


def record_acceptance(
    db: Session, *, episode: PlanGenerationEpisode, plan_id: int
) -> PlanGenerationEpisode:
    """A clinician accepted a plan. The clinical question is answered.

    The episode closes rather than staying open with an attempt to spare: an
    unused attempt after acceptance would let a second plan be generated
    against an answered question, producing exactly the conflicting active
    versions v7 forbids.
    """
    if episode.status in CLOSED_STATUSES:
        raise GenerationEpisodeError(f"a {episode.status} episode cannot accept a plan")
    episode.accepted_plan_id = plan_id
    _close(db, episode=episode, status=EPISODE_ACCEPTED, note="plan accepted by clinician")
    return episode


# Register C7-1. A newer episode whose every attempt ended like this produced
# nothing for the doctor to review, so it does not displace the plan an earlier
# episode produced. Any other job status (still generating or approving, a plan
# awaiting review, approved, rejected, held for clinician input) is work.
UNPRODUCTIVE_JOB_STATUSES = ("failed", "cancelled")
# Closed statuses that a successor imposed. `accepted` and `cancelled` are an
# episode's own ends and are never reinstated.
REINSTATABLE_EPISODE_STATUSES = (EPISODE_SUPERSEDED, EPISODE_EXHAUSTED)


def record_reinstated_acceptance(
    db: Session, *, episode: PlanGenerationEpisode, plan_id: int
) -> PlanGenerationEpisode:
    """A clinician accepted the plan of an episode that newer, unproductive
    episodes had superseded (register C7-1).

    The caller's approval claim verified, under the patient's admission lock,
    that no newer episode holds work. The newer episodes still open close
    (`cancelled`, with the reason), so no episode competes with the accepted
    plan and a later Generate opens a fresh one; the accepted episode records
    its plan.
    """
    if episode.status not in REINSTATABLE_EPISODE_STATUSES:
        raise GenerationEpisodeError(f"a {episode.status} episode cannot be reinstated")
    newer_open = (
        db.query(PlanGenerationEpisode)
        .filter(
            PlanGenerationEpisode.patient_id == episode.patient_id,
            PlanGenerationEpisode.clinic_id == episode.clinic_id,
            PlanGenerationEpisode.sequence > episode.sequence,
            PlanGenerationEpisode.status == EPISODE_OPEN,
        )
        .all()
    )
    for newer in newer_open:
        _close(
            db,
            episode=newer,
            status=EPISODE_CANCELLED,
            note=f"earlier episode {episode.id} plan accepted; this episode produced no plan",
        )
    episode.accepted_plan_id = plan_id
    _close(db, episode=episode, status=EPISODE_ACCEPTED, note="plan accepted by clinician")
    return episode


def cancel(db: Session, *, episode: PlanGenerationEpisode, reason: str) -> PlanGenerationEpisode:
    if not reason or not reason.strip():
        raise GenerationEpisodeError("a cancellation must say why")
    if episode.status in CLOSED_STATUSES:
        raise GenerationEpisodeError(f"this episode is already {episode.status}")
    _close(db, episode=episode, status=EPISODE_CANCELLED, note=reason.strip())
    return episode


# Which failure class each generation error code belongs to.
#
# The mapping is deliberately incomplete. A code that is not listed gets NO
# class rather than a guessed one -- and UNEXPECTED_ERROR is the case that
# matters. It means a bug in our own code, which is neither transient weather
# nor a statement about the patient record; labelling it either way would put a
# confident word on something nobody has diagnosed. `diagnosis` still catches it
# repeating, through the error CODE rather than the class.
_CODE_TO_CLASS: dict[str, str] = {
    "CANDIDATE_TECHNICAL_FAILURE": FAILURE_TRANSIENT,
    # These require reconciliation or a changed technical envelope. A cancelled
    # dispatch does not establish that the vendor did not bill it.
    "CANDIDATE_DISPATCH_UNRESOLVED": FAILURE_VALIDATION,
    "CANDIDATE_RECOVERY_EXHAUSTED": FAILURE_VALIDATION,
    "CANDIDATE_JOB_BUDGET_EXHAUSTED": FAILURE_VALIDATION,
    "PHYSICAL_CALL_CAP_REACHED": FAILURE_VALIDATION,
    "GENERATION_SPEND_CAP_REACHED": FAILURE_VALIDATION,
    "GENERATION_DEADLINE_EXPIRED": FAILURE_VALIDATION,
    "CANDIDATE_TECHNICAL_FAILURE:DISPATCH_UNRESOLVED": FAILURE_VALIDATION,
    "CANDIDATE_TECHNICAL_FAILURE:CONTEXT_CAPACITY": FAILURE_VALIDATION,
    "CANDIDATE_TECHNICAL_FAILURE:MISSING_REQUIRED_FIELDS": FAILURE_VALIDATION,
    "CANDIDATE_TECHNICAL_FAILURE:TECHNICAL_RECOVERY_EXHAUSTED": FAILURE_VALIDATION,
    # P1-T10 fix round 1 (review Important 3): an authored plan that never
    # binds an exercise to the registry fails the same way on an unchanged
    # retry -- the input is what is wrong, not the provider. Classifying it
    # TRANSIENT (the bare CANDIDATE_TECHNICAL_FAILURE family fallback) hid that
    # from `diagnosis()`, which excludes transient codes from
    # `reproducible_error_codes` on purpose ("a provider outage twice is not a
    # defect"). VALIDATION, following MISSING_REQUIRED_FIELDS above, so a
    # repeat is reported as reproducible while `public_failure` still returns
    # ("technical", True) through the `_RETRYABLE_VALIDATION` entry below.
    "CANDIDATE_TECHNICAL_FAILURE:REGISTRY_BINDING_MISSING": FAILURE_VALIDATION,
    # P1-T10 fix round 1 ruling 4: the registry offered NOTHING for this case,
    # not merely a phase pruned bare. VALIDATION like the row above -- a
    # deterministic input fact, not weather -- but deliberately absent from
    # `_RETRYABLE_VALIDATION` below: no fresh authoring can bind an exercise
    # the catalogue never had, so `public_failure` must say ("technical",
    # False), not offer a retry the same empty pool will fail identically.
    "CANDIDATE_TECHNICAL_FAILURE:REGISTRY_POOL_EMPTY": FAILURE_VALIDATION,
    # A policy or configuration gap: a retry cannot classify the field.
    "CANDIDATE_TECHNICAL_FAILURE:UNKNOWN_PRIVACY_CLASSIFICATION": FAILURE_VALIDATION,
    # C4: a completed evidence search found nothing for this case's questions.
    # The empty answer is checkpointed, so retrying this job cannot change it;
    # an unreachable source is EVIDENCE_SOURCE_UNREACHABLE instead. Validation,
    # not data: today's web client renders a `data` failure as a hold.
    "CANDIDATE_TECHNICAL_FAILURE:EVIDENCE_NOT_FOUND": FAILURE_VALIDATION,
    # Clinical HOLDs have their own needs_clinician_input terminal state. A
    # restrictive nonacute BLOCK is a policy/data-access precondition, not a
    # transient provider crash and not permission to regenerate unchanged.
    "CANDIDATE_HELD": FAILURE_DATA,
    # R1: an acute-danger signal beside a privacy stop. A clinical stop, not a
    # retry: the privacy stop withheld its details from the record.
    "CANDIDATE_HELD:ACUTE_SIGNAL_UNDER_PRIVACY_STOP": FAILURE_CLINICAL,
    "CANDIDATE_HELD:AUTHOR_ABSTAINED:CONTRAINDICATED": FAILURE_CLINICAL,
    "CANDIDATE_HELD:AUTHOR_ABSTAINED:INSUFFICIENT_INFORMATION": FAILURE_CLINICAL,
    # C4: an author with no usable evidence is technical and retryable, and the
    # runner reports it as CANDIDATE_TECHNICAL_FAILURE:evidence_unavailable.
    # This held code is written by nothing; it stays for any earlier record.
    "CANDIDATE_HELD:AUTHOR_ABSTAINED:EVIDENCE_UNAVAILABLE": FAILURE_TRANSIENT,
    # The provider, the network, the clock. Nothing about the request was
    # wrong, so the same input may well succeed next time.
    "LLM_UPSTREAM_ERROR": FAILURE_TRANSIENT,
    # v1.1 taxonomy refinement (2026-09-01): provider failures now land as
    # precise codes. All remain transient FROM THE PATIENT RECORD'S
    # PERSPECTIVE - the same input can succeed once the provider recovers or
    # the account is funded.
    "PROVIDER_RATE_LIMIT": FAILURE_TRANSIENT,
    "PROVIDER_TIMEOUT": FAILURE_TRANSIENT,
    "PROVIDER_UNAVAILABLE": FAILURE_TRANSIENT,
    "PROVIDER_5XX": FAILURE_TRANSIENT,
    "PROVIDER_AUTH_FAILURE": FAILURE_TRANSIENT,
    # No credit/quota: our infrastructure, not the case. Transient in the
    # episode's sense (the same request succeeds once the account is funded),
    # so the doctor's Retry is offered; the job itself stops at once.
    "PROVIDER_QUOTA_EXHAUSTED": FAILURE_TRANSIENT,
    # OWNER CONTRACT (2026-10-10): causes that now stop a job at once
    # (ai_service_wait.STOP_IMMEDIATELY_ALERTS) carry a class like every
    # terminal failure; none is the case's fault.
    "PROVIDER_NOT_CONFIGURED": FAILURE_TRANSIENT,
    "SOURCE_PERMISSION_REQUIRED": FAILURE_TRANSIENT,  # Retry admitted once the grant is recorded
    "JOB_TIMEOUT": FAILURE_TRANSIENT,
    # THE TWO INTERRUPTION CODES, which were missing from this map entirely.
    #
    # Both are written to `plan_generation_jobs.error_code` on a real failure --
    # `STALE_ABANDONED` when a job's worker stops heartbeating, `PROCESS_RESTART`
    # when orphan recovery gives up after a deploy or crash -- and neither had a
    # class. `failure_class` has exactly one writer, `class_for_code`, so both
    # left it NULL and every consumer had to guess.
    #
    # They are TRANSIENT, and the system already says so in its own words: the
    # message stored beside STALE_ABANDONED reads "Generation was interrupted
    # (server restart or timeout); please retry." A doctor was being shown an
    # unclassified technical failure, with the retry advice withheld, for the one
    # failure where retrying is exactly right.
    # The plan generated; its tamper-evident audit row could not be written, so
    # the job fails closed rather than offer a plan the system cannot account
    # for. Unclassified until now, which left it with no class line at all --
    # the copy had to carry the whole meaning alone. TRANSIENT because it says
    # nothing about the plan or the case: the write failed, and the same request
    # can succeed once the ledger is writable again.
    "EVIDENCE_LEDGER_WRITE_FAILED": FAILURE_TRANSIENT,
    "STALE_ABANDONED": FAILURE_TRANSIENT,
    "PROCESS_RESTART": FAILURE_TRANSIENT,
    "TOOL_CALL_MISSING": FAILURE_TRANSIENT,
    # Repair the deployed service; retrying the same paid call cannot repair a
    # missing package or a local response-processing implementation fault.
    "LLM_POSTPROCESSING_ERROR": FAILURE_VALIDATION,
    "LLM_RUNTIME_DEPENDENCY_MISSING": FAILURE_VALIDATION,
    # The stored request cannot be read back (a rotated-away key, a corrupt
    # row). A retry reads the same bytes; the case has to be submitted again.
    "JOB_PAYLOAD_UNREADABLE": FAILURE_VALIDATION,
    # The stored request carries fields this worker's build does not know: it
    # was enqueued by a newer build. Refused before the claim, nothing judged
    # and nothing bought; a worker of the request's build runs the retry
    # (ledger OM-13, owner decision CS-6: fail closed).
    "JOB_VERSION_UNSUPPORTED": FAILURE_TRANSIENT,
    # A request outside the three-call contract, refused before it was sent
    # (X-SM): the pipeline's defect, which the same job meets again.
    "LOGICAL_CALL_CONTRACT_REFUSED": FAILURE_VALIDATION,
    "CANDIDATE_TECHNICAL_FAILURE:LOCAL_RUNTIME_FAILURE": FAILURE_VALIDATION,
    # The build changed the prompt, schema or policy under a checkpointed job.
    # Technical and retryable (program C5): the retry discards the checkpoint
    # and runs every layer under the new contract. A deploy is not a defect,
    # so a repeat is not counted as one either (diagnosis()).
    "CONTRACT_CHANGED": FAILURE_TRANSIENT,
    # The database was unreachable past the outage retry. Nothing about the
    # case was wrong, and the same job resumes once it is back.
    "DATABASE_UNAVAILABLE": FAILURE_TRANSIENT,
    # v1.1 §13 names LLM_TRUNCATED separately from an empty/absent tool call,
    # and the two need OPPOSITE remedies: an absent result is usually transient
    # and worth retrying, while truncation means the answer did not fit and an
    # identical retry fails identically. Classified as validation rather than
    # transient for exactly that reason -- the OUTPUT failed a check; the
    # provider was healthy.
    "LLM_TRUNCATED": FAILURE_VALIDATION,
    # The opposite of LLM_TRUNCATED: the provider's answer degenerated into an
    # endless whitespace run (openai/openai-node#1185), a sampling fault of one
    # response. Nothing about the case or its budget caused it, and the same
    # request can succeed, so it is transient and the job is retryable.
    "LLM_DEGENERATE_OUTPUT": FAILURE_TRANSIENT,
    # A per-call deadline expired on a right-sized route: the case is larger
    # than its route allows. Retrying unchanged fails identically (audit
    # A-F6), so it is NOT transient; it needs a shorter case or a clinician
    # reconciliation that changes the class.
    "LLM_TIMEOUT": FAILURE_VALIDATION,
    # C4-7: the remaining generation deadline could not fund the next call;
    # nothing was dispatched. A retry opens a new episode with a new clock
    # (recovery_budget.generation_started_at) and replays completed stages,
    # so it can finish: validation, retryable (below), and it resets nothing.
    "GENERATION_DEADLINE_REACHED": FAILURE_VALIDATION,
    # A continuation signal, not a fault: completed stages resume.
    "CANDIDATE_JOB_BUDGET_BOUNDARY": FAILURE_TRANSIENT,
    # Refused before the network; operator repair, not a retry.
    "UNLEDGERED_DISPATCH": FAILURE_VALIDATION,
    "CONTEXT_OVERFLOW": FAILURE_VALIDATION,
    "VERIFICATION_CAPACITY_EXCEEDED": FAILURE_VALIDATION,
    # The request or the generated output failed a check.
    "SCHEMA_VALIDATION_FAILED": FAILURE_VALIDATION,
    "PROVIDER_REQUEST_INVALID": FAILURE_VALIDATION,
    "LANGUAGE_MISMATCH": FAILURE_VALIDATION,
    # NCBI could not be reached. An outage says nothing about the plan or the
    # case, and the same request later succeeds.
    "EVIDENCE_SOURCE_UNREACHABLE": FAILURE_TRANSIENT,
    "PLAN_LIMIT_EXCEEDED": FAILURE_VALIDATION,
    # Refused on safety grounds. Retrying an unchanged request asks the same
    # unsafe question again.
    "SAFETY_BLOCKED": FAILURE_CLINICAL,
    "SAFETY_INTERPRETATION_BLOCKED": FAILURE_CLINICAL,
    "LATERALITY_MISMATCH": FAILURE_CLINICAL,
    # Refusing to build a plan on claims that could not be grounded in the
    # retrieved evidence IS a clinical decision -- the strongest one this
    # system makes. It was absent here, so `class_for_code` returned None and
    # the doctor's screen rendered a fail-CLOSED evidence refusal under
    # "Technical failure", beside a retry affordance. Retrying an unchanged
    # case asks the same ungroundable question again.
    #
    # Observed live 2026-09-02, job 4e6fd3cc (uz-Cyrl neurological, 678s,
    # $1.27): 41 consequential claim paths came back unsupported after a
    # correction pass, and the doctor was told the system had broken.
    "CLAIM_EVIDENCE_BLOCKED": FAILURE_CLINICAL,
    # MOVED from validation, and the two now agree. A grounded claim with no
    # PMID that resolves is the same kind of fail-closed evidence refusal as
    # CLAIM_EVIDENCE_BLOCKED above -- a decision about what may be said about
    # this patient, not a malformed request. It sat under validation only
    # because the code it shares also covered an NCBI outage, which has now
    # been split out as EVIDENCE_SOURCE_UNREACHABLE.
    "EVIDENCE_VERIFICATION_FAILED": FAILURE_CLINICAL,
    # The registry being unreachable is not a statement about the patient. It
    # is our infrastructure, and the same request succeeds once it returns.
    "EXERCISE_REGISTRY_UNAVAILABLE": FAILURE_TRANSIENT,
    # The patient record is missing, inaccessible or lacks a precondition.
    "PATIENT_NOT_FOUND": FAILURE_DATA,
    "CLINICAL_DOCUMENT_UNAVAILABLE": FAILURE_DATA,
    "TENANCY_VIOLATION": FAILURE_DATA,
}


# EVERY PIPELINE FAILURE KIND HAS ONE STATED CLASS AND ONE STATED RETRY ANSWER
# (EV-6). The runner writes `CANDIDATE_TECHNICAL_FAILURE:<kind>` for a pipeline
# stop without a classified provider cause. Until 2026-10-04 only a handful of
# kinds were listed and every other one inherited the bare family's TRANSIENT
# through the `family:reason` fallback: staging job a0ec0a4d's content stop
# (`evidence_unavailable`, after three paid calls, no provider fault at all)
# was labelled transient weather, and `claim_unverified`, `invalid_json`,
# `output_truncated` and others were too. The class says what kind of fault
# it was; `retryable` says whether a retry of THIS job can change the outcome:
# a transient fault can clear, and a decision on model output is re-made by
# a fresh call (candidate_checkpoint.reset_for_retry resets the producing
# layer). A deterministic server, policy or input fact is not retryable.
# `test_every_failure_kind_has_one_truthful_class` refuses a new kind that is
# not listed here, so the fallback cannot classify one silently again.
CANDIDATE_TECHNICAL_KINDS: dict[str, tuple[str, bool]] = {
    # A model answer failed a check; a fresh call answers again.
    "LLM_TIMEOUT": (FAILURE_VALIDATION, True),
    "INVALID_JSON": (FAILURE_VALIDATION, True),
    "MISSING_REQUIRED_FIELDS": (FAILURE_VALIDATION, True),
    "UNKNOWN_ID_REFERENCED": (FAILURE_VALIDATION, True),
    "VERIFIER_OMITTED_CLAIM": (FAILURE_VALIDATION, True),
    "CLAIM_UNVERIFIED": (FAILURE_VALIDATION, True),
    "REPAIR_FAILED": (FAILURE_VALIDATION, True),
    "OUTPUT_TRUNCATED": (FAILURE_VALIDATION, True),
    "REGISTRY_BINDING_MISSING": (FAILURE_VALIDATION, True),
    "TECHNICAL_RECOVERY_EXHAUSTED": (FAILURE_VALIDATION, True),
    # The author declined over a NON-empty pack (an empty one is written as
    # EVIDENCE_NOT_FOUND below); a fresh authoring can write the plan.
    "EVIDENCE_UNAVAILABLE": (FAILURE_VALIDATION, True),
    # Provider, network or source weather.
    "PROVIDER_UNAVAILABLE": (FAILURE_TRANSIENT, True),
    "DEGENERATE_OUTPUT": (FAILURE_TRANSIENT, True),
    "EVIDENCE_SOURCE_UNREACHABLE": (FAILURE_TRANSIENT, True),
    "REGISTRY_SOURCE_UNREACHABLE": (FAILURE_TRANSIENT, True),
    "JOB_BUDGET_BOUNDARY": (FAILURE_TRANSIENT, True),
    # Deterministic: the same job meets the same fact again.
    "LOCAL_RUNTIME_FAILURE": (FAILURE_VALIDATION, False),
    "UNKNOWN_PRIVACY_CLASSIFICATION": (FAILURE_VALIDATION, False),
    "ARTIFACT_LINEAGE_UNAVAILABLE": (FAILURE_VALIDATION, False),
    "POLICY_BUNDLE_UNUSABLE": (FAILURE_VALIDATION, False),
    "DISPATCH_UNRESOLVED": (FAILURE_VALIDATION, False),
    "CONTEXT_CAPACITY": (FAILURE_VALIDATION, False),
    "REGISTRY_POOL_EMPTY": (FAILURE_VALIDATION, False),
    "SOURCE_PREPARATION_UNRESOLVED": (FAILURE_VALIDATION, False),
    # A source's own reviewed grant decision refused a use the run cannot do
    # without (failure_policy.SOURCE_PERMISSION_REFUSED). A decision, not an
    # outage: the same job meets the same refusal until an operator records a
    # grant, so no retry is promised (owner order 2026-10-09).
    "SOURCE_PERMISSION_REFUSED": (FAILURE_VALIDATION, False),
    # No row of the layer-call map names the failure (ledger C1-8): nothing
    # proves a retry can help, so none is promised.
    "UNCLASSIFIED_TECHNICAL_FAILURE": (FAILURE_VALIDATION, False),
    # The searches are checkpointed and the author declined over them.
    "EVIDENCE_NOT_FOUND": (FAILURE_VALIDATION, False),
}
_CANDIDATE_FAMILY = "CANDIDATE_TECHNICAL_FAILURE"
for _kind, (_class, _retry) in CANDIDATE_TECHNICAL_KINDS.items():
    _code = f"{_CANDIDATE_FAMILY}:{_kind}"
    # The explicit rows above keep their rationale; they may not disagree.
    if _CODE_TO_CLASS.setdefault(_code, _class) != _class:
        raise RuntimeError(f"{_code} has two failure classes")


def class_for_code(error_code: str | None) -> str | None:
    """The failure class for a generation error code, or None if unknown.

    None is a real answer here, not a fallback. See _CODE_TO_CLASS.
    """
    if not error_code:
        return None
    normalized = error_code.strip().upper()
    exact = _CODE_TO_CLASS.get(normalized)
    if exact is not None:
        return exact

    # Some stages qualify a stable error family with a machine-readable reason,
    # for example `SAFETY_INTERPRETATION_BLOCKED:immediate_clinical_review_required`.
    # The reason is useful for the clinician, but it must not make the episode
    # forget the already-known failure class. Unknown families still stay NULL.
    family, separator, _reason = normalized.partition(":")
    if family == _CANDIDATE_FAMILY:
        # Every pipeline kind is listed above; an unlisted reason is a kind
        # nobody classified, and None says so instead of guessing TRANSIENT.
        return None
    return _CODE_TO_CLASS.get(family) if separator else None


# A-DUR-1 / A-DUR-4 / C4: a call that timed out, overflowed its output or stayed
# malformed after its one same-tier retry is still worth a retry of the JOB,
# which resets the failed layer and resumes from the checkpoint (C5). The
# episode keeps classifying them `validation`. Matched as a family or a code.
_RETRYABLE_VALIDATION = frozenset(
    {
        "LLM_TIMEOUT",
        "GENERATION_DEADLINE_REACHED",
        "LLM_TRUNCATED",
        "CANDIDATE_RECOVERY_EXHAUSTED",
        # Pipeline kinds (CANDIDATE_TECHNICAL_FAILURE:<kind>) answer from
        # CANDIDATE_TECHNICAL_KINDS, not from this set.
        # The incumbent's malformed output after its retry: C4 gives it the
        # candidate's answer, so P2-T5 admits both alike.
        "SCHEMA_VALIDATION_FAILED",
    }
)


def public_failure(status: str | None, error_code: str | None) -> tuple[str | None, bool | None]:
    """The job record's (outcome_kind, retryable), per program contracts C3 and C4.

    `clinical` for a job held for the doctor, and for a clinical block that
    ended as `failed`; any other failed job is `technical` and says whether
    POST /jobs/{id}/retry can help. None for anything else. P2-T5 calls this
    for the job record and for retry admission. There is one projection, not two.
    """
    if status == "needs_clinician_input":
        return "clinical", None
    if status != "failed":
        return None, None
    if class_for_code(error_code) == FAILURE_CLINICAL:
        # A clinical block that ended as `failed` (LATERALITY_MISMATCH,
        # SAFETY_BLOCKED, CLAIM_EVIDENCE_BLOCKED on the incumbent) is a clinical
        # stop; calling it technical would offer a retry that cannot help.
        return "clinical", False
    normalized = (error_code or "").strip().upper()
    family, _, kind = normalized.partition(":")
    if family == _CANDIDATE_FAMILY and kind:
        stated = CANDIDATE_TECHNICAL_KINDS.get(kind)
        return "technical", bool(stated and stated[1])
    return "technical", (
        class_for_code(error_code) == FAILURE_TRANSIENT
        or normalized in _RETRYABLE_VALIDATION
        or normalized.partition(":")[0] in _RETRYABLE_VALIDATION
    )


def classify_failure(failure_class: str) -> str:
    if failure_class not in FAILURE_CLASSES:
        raise GenerationEpisodeError(
            f"unknown failure class {failure_class!r}; "
            f"allowed: {', '.join(sorted(FAILURE_CLASSES))}"
        )
    return failure_class


def diagnosis(db: Session, *, episode: PlanGenerationEpisode) -> dict:
    """What this episode has learned, including whether a defect reproduces.

    v7: "Retries must not hide reproducible defects." Two attempts failing the
    same non-transient way is not bad luck — the input is wrong and trying a
    third time will fail identically. Saying so is the difference between a
    doctor fixing the data and a doctor pressing the button again.
    """
    # A REFRESH DOES NOT ERASE WHAT THE CHAIN ALREADY LEARNED.
    #
    # After two attempts the episode closes and a REFRESHED one opens with a
    # fresh budget. Reading only this episode's jobs meant every refresh reset
    # `has_reproducible_defect` to False and the interface offered the retry
    # button again for a failure that reproduces deterministically: 11 episodes
    # for one patient in 75 minutes on 2026-09-03 (audit H2-1.2). The chain is
    # walked through `supersedes_episode_id`, bounded, so the diagnosis is
    # about the CLINICAL QUESTION rather than about the latest button press.
    jobs = attempts(db, episode=episode)
    chain_jobs = list(jobs)
    _seen_ep = {episode.id}
    _ancestor = episode
    for _ in range(_DIAGNOSIS_CHAIN_DEPTH):
        _prev_id = getattr(_ancestor, "supersedes_episode_id", None)
        if not _prev_id or _prev_id in _seen_ep:
            break
        _seen_ep.add(_prev_id)
        _ancestor = (
            db.query(PlanGenerationEpisode).filter(PlanGenerationEpisode.id == _prev_id).first()
        )
        if _ancestor is None:
            break
        chain_jobs.extend(attempts(db, episode=_ancestor))

    failures = [j.failure_class for j in chain_jobs if j.failure_class]
    non_transient = [f for f in failures if f in NON_TRANSIENT_FAILURES]

    repeated = sorted({f for f in non_transient if non_transient.count(f) >= 2})

    # A repeating error CODE is evidence too, and it is the only evidence for
    # failures nobody classified -- UNEXPECTED_ERROR above all. Codes known to
    # be transient are excluded: a provider outage twice is not a defect.
    codes = [
        j.error_code
        for j in chain_jobs
        if j.error_code and class_for_code(j.error_code) != FAILURE_TRANSIENT
    ]
    repeated_codes = sorted({c for c in codes if codes.count(c) >= 2})

    return {
        "episode_id": episode.id,
        "status": episode.status,
        "episode_type": episode.episode_type,
        "sequence": episode.sequence,
        "attempts_used": len(jobs),
        "attempt_limit": episode.attempt_limit,
        "attempts_remaining": attempts_remaining(db, episode=episode),
        "failure_classes": failures,
        # A reproducible defect is a finding about the request, not a reason to
        # retry. Surfaced so the interface can say what to fix instead of
        # offering the button again.
        "has_reproducible_defect": bool(repeated or repeated_codes),
        "reproducible_failure_classes": repeated,
        "reproducible_error_codes": repeated_codes,
        "all_failures_transient": bool(failures) and not non_transient,
        # What the whole chain has spent on this clinical question, so a caller
        # can refuse a third identical paid attempt rather than count to two
        # again after every refresh.
        "chain_attempts_used": len(chain_jobs),
        "chain_episodes": len(_seen_ep),
    }


def history(db: Session, *, patient_id: int) -> list[dict]:
    """Every episode for a patient, in the order they happened."""
    rows = (
        db.query(PlanGenerationEpisode)
        .filter(PlanGenerationEpisode.patient_id == patient_id)
        .order_by(PlanGenerationEpisode.sequence.asc())
        .all()
    )
    return [
        {
            "id": e.id,
            "sequence": e.sequence,
            "episode_type": e.episode_type,
            "status": e.status,
            "attempt_limit": e.attempt_limit,
            "attempts_used": attempts_used(db, episode=e),
            "supersedes_episode_id": e.supersedes_episode_id,
            "refresh_reason": e.refresh_reason,
            "accepted_plan_id": e.accepted_plan_id,
            "opened_at": e.opened_at.isoformat() if e.opened_at else None,
            "closed_at": e.closed_at.isoformat() if e.closed_at else None,
        }
        for e in rows
    ]
