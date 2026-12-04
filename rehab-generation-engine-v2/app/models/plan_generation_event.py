"""Append-only state/event ledger for plan generation (v1.1 §2 + Addendum).

The Addendum requires generation state changes and their event records to be
committed atomically in the same PostgreSQL transaction — an *atomic
state/event ledger*. `plan_generation_jobs` holds current state;
`plan_generation_episodes` is an attempt container; neither is a from→to
transition trail. This table is that trail.

Ordering: `id` is a global BIGSERIAL; per-job ordering is `(job_id, id)`.
A per-job seq counter was deliberately rejected — it needs cross-process
coordination whose failure mode would be either a lost clinical transition
or a serialization stall, and the global id gives the same ordering for free.

`meta` is SANITIZED, technical-only (codes, attempt numbers, worker ids).
Clinical content never enters this table; the encrypted forensics on the job
row carry that under their own key.
"""

from datetime import datetime, timezone

from sqlalchemy import JSON, BigInteger, Column, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.sql import func

from app.db.database import Base


class PlanGenerationEvent(Base):
    __tablename__ = "plan_generation_events"

    # BigInteger on Postgres; plain Integer on SQLite, whose rowid
    # autoincrement only binds to INTEGER PRIMARY KEY.
    id = Column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    # The trail belongs to its job: the database enforces plan_generation_jobs.id
    # ON DELETE CASCADE, deferred to commit (v1150), so retention and erasure
    # take the trail with the job. It never outlives the job.
    job_id = Column(
        String(64),
        ForeignKey(
            "plan_generation_jobs.id",
            name="plan_generation_events_job_id_fkey",
            ondelete="CASCADE",
            deferrable=True,
            initially="DEFERRED",
        ),
        nullable=False,
    )
    from_state = Column(String(32), nullable=False)
    to_state = Column(String(32), nullable=False)
    event_type = Column(String(64), nullable=False)
    attempt = Column(Integer, nullable=True)
    # PostgreSQL now() means transaction start. A terminal event inserted after
    # a slow provider call must not be dated before that call. ORM writers use
    # actual insertion time; the server default remains for legacy SQL writers.
    at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
    )
    # Plain JSON: portable across Postgres and the SQLite test databases; an
    # append-only audit trail gains nothing from JSONB operators.
    meta = Column(JSON, nullable=True)
    # PostgreSQL trigger stamps these only for privileged technical settlement.
    # Nullable historical rows carry no inferred operator authority.
    settlement_db_role = Column(String(63), nullable=True)
    settlement_session_role = Column(String(63), nullable=True)

    __table_args__ = (
        Index("ix_plan_generation_events_job", "job_id", "id"),
        # Per-job event-type lookups (notice acknowledgement, free claims, latest
        # manual retry, waits) read (job_id, event_type), never the whole job
        # history or the whole table (v1211).
        Index("ix_plan_generation_events_job_type", "job_id", "event_type"),
    )
