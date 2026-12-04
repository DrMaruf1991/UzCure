"""One durable checkpoint entry of a generation job: a stage record or a snapshot (DB-2).

The checkpoint was one encrypted document on `plan_generation_jobs.candidate_checkpoint_json`,
rewritten whole (decrypt, merge, re-encrypt) under the job's row lock at every stage, and decrypted
whole by every poll (ledger DB-2 / W6-f / OM-23 / OM-24 / HX L-34: 36 locked transactions and 18
full re-encryptions per job, ~74% of WAL). Decision: one row per entry. The job column keeps only
the identity header; each entry is encrypted on its own and written once per change.

`entry_key` ("llm:<stage>:<prompt sha>", "evidence:<sha>", "registry:<...>", "retry:<stage>") and
`state` (pending, complete, failed, ...) are structural, never clinical, and stay plaintext so a
poll reads the dispatch condition without decrypting any stage payload. `value` holds the payload
(response references, evidence and registry snapshots) encrypted.
"""

from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.sql import func

from app.core.encryption import EncryptedJSON
from app.db.database import Base


class PlanGenerationCheckpointEntry(Base):
    __tablename__ = "plan_generation_checkpoint_entries"
    __table_args__ = (UniqueConstraint("job_id", "entry_key", name="uq_plan_checkpoint_entry_key"),)

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    job_id = Column(
        String(36),
        ForeignKey("plan_generation_jobs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    entry_key = Column(String(255), nullable=False)
    state = Column(String(40), nullable=True)
    value = Column(EncryptedJSON, nullable=False)
    updated_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


# The entries are part of the job's storage. A schema built from the ORM (the
# test harnesses' create_all over a list of tables) that builds the job table
# builds this one with it, and drops it first. Migrations build production
# (v1155); these listeners run only for metadata create_all/drop_all.
def _create_with_jobs(target, connection, **kw):
    # A metadata create_all that already plans this table creates it itself (in
    # FK order, after the job table). Creating it here as well made that
    # create_all fail with DuplicateTable on PostgreSQL: its existence check ran
    # before this listener (every PG-gated test errored at session setup, E4-2).
    runner = kw.get("_ddl_runner")
    planned = getattr(runner, "tables", None)
    if kw.get("_is_metadata_operation") and (
        planned is None or PlanGenerationCheckpointEntry.__table__ in planned
    ):
        return
    PlanGenerationCheckpointEntry.__table__.create(connection, checkfirst=True)


def _drop_before_jobs(target, connection, **kw):
    PlanGenerationCheckpointEntry.__table__.drop(connection, checkfirst=True)


def _bind_to_job_table() -> None:
    from sqlalchemy import event

    from app.models.plan_generation_job import PlanGenerationJob

    table = PlanGenerationJob.__table__
    if not event.contains(table, "after_create", _create_with_jobs):
        event.listen(table, "after_create", _create_with_jobs)
        event.listen(table, "before_drop", _drop_before_jobs)


_bind_to_job_table()
