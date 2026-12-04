"""Generation episodes — v7 section 20.

    "For the INITIAL GENERATION EPISODE, permit up to TWO clinician-initiated
     attempts when the previous attempt failed or did not yield an accepted
     plan. They must not create duplicate plans, duplicate billing or
     conflicting active versions."

    "A THIRD generation request starts a clearly identified REFRESHED
     rehabilitation-plan generation episode, reloading the latest patient state
     and producing a new candidate instead of blindly replaying stale/corrupted
     work."

    "Retries must not hide reproducible defects. Distinguish transient failures
     from validation/clinical/data failures."

WHAT AN EPISODE IS, AND WHY IT IS NOT A JOB

`plan_generation_jobs` already tracks one execution: its worker, heartbeat and
`attempt_count`, which bounds how many times a CRASHED PROCESS may resume that
same job. That is machine-level resumption and it is not what section 20 is
about.

An episode is the CLINICIAN's budget. A doctor who asks for a plan, gets an
unusable one, and asks again has made two attempts at one clinical question.
Those two attempts are one episode: one billable act, one candidate stream, one
answer. Without this grouping, "two attempts" has nothing to count and each
retry looks like a fresh request that may be billed and may produce a competing
active plan.

WHY THE THIRD REQUEST IS DIFFERENT IN KIND

Not a third attempt with a bigger number — a new episode. By the time two
attempts have failed, whatever the first one loaded may be stale, and replaying
it is how a system produces a confidently wrong plan from a patient state that
has since changed. A refreshed episode reloads. `supersedes_episode_id` keeps
the chain visible so nobody mistakes a fresh look for a retry.

WHY FAILURES ARE CLASSIFIED

A provider timeout and a contraindication refusal both leave a failed attempt,
and treating them alike is how a real defect gets spent as retry budget. If two
attempts fail the same non-transient way, that is not bad luck — it reproduces,
and the episode says so rather than quietly offering another go.
"""

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.sql import func

from app.db.database import Base

# v7: "permit up to two clinician-initiated attempts". Stored on the row as
# well as defined here, so an episode records the budget that actually applied
# to it rather than the one that happens to be configured when it is read back.
DEFAULT_ATTEMPT_LIMIT = 2

EPISODE_INITIAL = "initial"
EPISODE_REFRESHED = "refreshed"

# open        -> attempts remain, or one is in flight
# accepted    -> a clinician accepted a plan; the clinical question is answered
# exhausted   -> the attempt budget is spent with nothing accepted
# superseded  -> a refreshed episode took over
# cancelled   -> abandoned deliberately
EPISODE_OPEN = "open"
EPISODE_ACCEPTED = "accepted"
EPISODE_EXHAUSTED = "exhausted"
EPISODE_SUPERSEDED = "superseded"
EPISODE_CANCELLED = "cancelled"

CLOSED_STATUSES = frozenset(
    {EPISODE_ACCEPTED, EPISODE_EXHAUSTED, EPISODE_SUPERSEDED, EPISODE_CANCELLED}
)

# Why an attempt failed, which decides whether trying again is reasonable.
#
#   transient   the provider, the network or a timeout. Nothing about the
#               request was wrong; the same input may well succeed.
#   validation  the request or the generated output failed a check.
#   clinical    refused on safety grounds — contraindication, unsafe dose.
#   data        the patient record is missing or self-contradictory.
#
# The last three describe the INPUT, not the weather. Repeating them changes
# nothing, which is exactly why they must not silently consume attempts.
FAILURE_TRANSIENT = "transient"
FAILURE_VALIDATION = "validation"
FAILURE_CLINICAL = "clinical"
FAILURE_DATA = "data"

NON_TRANSIENT_FAILURES = frozenset({FAILURE_VALIDATION, FAILURE_CLINICAL, FAILURE_DATA})
FAILURE_CLASSES = frozenset({FAILURE_TRANSIENT}) | NON_TRANSIENT_FAILURES


class PlanGenerationEpisode(Base):
    """One clinical question about one patient, and the attempts to answer it."""

    __tablename__ = "plan_generation_episodes"
    __table_args__ = (
        CheckConstraint(
            "episode_type IN ('initial', 'refreshed')",
            name="ck_generation_episode_type",
        ),
        CheckConstraint(
            "status IN ('open', 'accepted', 'exhausted', 'superseded', 'cancelled')",
            name="ck_generation_episode_status",
        ),
        CheckConstraint("attempt_limit >= 1", name="ck_generation_episode_limit"),
        CheckConstraint("sequence >= 1", name="ck_generation_episode_sequence"),
        # Two episodes claiming the same position for one patient would make
        # "which one is current" unanswerable.
        Index(
            "uq_generation_episode_sequence",
            "patient_id",
            "sequence",
            unique=True,
        ),
        Index("ix_generation_episode_patient_status", "patient_id", "status"),
    )

    id = Column(Integer, primary_key=True)
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=False, index=True
    )
    opened_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)

    episode_type = Column(String(20), nullable=False, default=EPISODE_INITIAL, index=True)
    # 1 for the initial episode, then 2, 3 ... for each refreshed one. Makes
    # "this is the third time we have looked at this patient" a fact rather
    # than something to be reconstructed from timestamps.
    sequence = Column(Integer, nullable=False, default=1)

    status = Column(String(20), nullable=False, default=EPISODE_OPEN, index=True)
    attempt_limit = Column(Integer, nullable=False, default=DEFAULT_ATTEMPT_LIMIT)

    supersedes_episode_id = Column(
        Integer, ForeignKey("plan_generation_episodes.id", ondelete="RESTRICT"), nullable=True
    )
    refresh_reason = Column(Text, nullable=True)

    accepted_plan_id = Column(Integer, nullable=True, index=True)

    opened_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    closed_at = Column(DateTime(timezone=True), nullable=True)
    closure_note = Column(Text, nullable=True)
