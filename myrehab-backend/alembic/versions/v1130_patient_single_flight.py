"""v1130: at most one queued or running generation per patient and clinic (C6).

Two concurrent jobs for one patient were allowed whenever the text differed,
the key was fresh or the doctor differed (durability review §1): each a full
bill and a competing draft. A partial UNIQUE index makes the database refuse
the second; POST /api/plans/jobs answers with the job already in flight.

Rows that already violate it are collapsed first: the running one (else the
oldest) is kept and the others are cancelled with a stated reason and one
`collapsed_patient_single_flight` event each. PostgreSQL and SQLite run the
same window function.

The index is built inside the migration's transaction, NOT CONCURRENTLY,
departing from v1084 (the Inbox index on this same table). A UNIQUE
CONCURRENTLY build that meets a racing duplicate leaves an INVALID index
behind, and the check by name below would then accept it: v970 did exactly
that on production, and v1100 exists because of it. Built in the transaction,
a racing duplicate fails the migration loudly instead. The cost: writes to
plan_generation_jobs wait until the whole upgrade commits (alembic/env.py runs
every pending revision in one transaction), so the release drains in-flight
jobs first. On PostgreSQL the table is locked SHARE ROW EXCLUSIVE before the
collapse, so an insert from the old code cannot land between the collapse and
the index build.

Revision ID: v1130_patient_single_flight
Revises: v1116_doctor_verification_evidence
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import inspect, text

revision = "v1130_patient_single_flight"
down_revision = "v1116_doctor_verification_evidence"
branch_labels = None
depends_on = None

_TABLE = "plan_generation_jobs"
_INDEX = "uq_plan_job_patient_single_flight"
_PREDICATE = "status IN ('queued', 'running') AND patient_id IS NOT NULL"
_LOSERS = """
    SELECT id FROM (
        SELECT id, row_number() OVER (
            PARTITION BY clinic_id, patient_id
            ORDER BY CASE WHEN status = 'running' THEN 0 ELSE 1 END, created_at, id
        ) AS position
        FROM plan_generation_jobs
        WHERE status IN ('queued', 'running') AND patient_id IS NOT NULL
    ) ranked
    WHERE position > 1
"""
_COLLAPSE = f"""
    UPDATE plan_generation_jobs
    SET status = 'cancelled',
        cancellation_reason = 'collapsed_patient_single_flight_v1130',
        completed_at = CURRENT_TIMESTAMP
    WHERE id IN ({_LOSERS})
"""


def _has_index(bind) -> bool:
    return any(ix.get("name") == _INDEX for ix in inspect(bind).get_indexes(_TABLE))


def upgrade() -> None:
    bind = op.get_bind()
    if _has_index(bind):
        return
    if bind.dialect.name == "postgresql":
        # Queued behind one long transaction, the lock stalls every writer
        # (enqueue, heartbeat, progress, cancel) queued behind it; failing after
        # 5 s is the cheaper outcome, as in v1132 and v1133. SET LOCAL holds to
        # the end of the upgrade's one transaction, which this revision opens.
        bind.execute(text("SET LOCAL lock_timeout = '5s'"))
        # Blocks every writer, not readers, until the upgrade commits.
        bind.execute(text(f"LOCK TABLE {_TABLE} IN SHARE ROW EXCLUSIVE MODE"))
    if bind.dialect.update_returning:
        collapsed = bind.execute(text(_COLLAPSE + " RETURNING id")).scalars().all()
    else:
        collapsed = bind.execute(text(_LOSERS)).scalars().all()
        bind.execute(text(_COLLAPSE))
    if collapsed:
        # §22.6: a system-triggered state change leaves a durable event. The
        # prior state is not returned, so it is written as recovery's bulk
        # release writes it.
        bind.execute(
            text(
                "INSERT INTO plan_generation_events (job_id, from_state, to_state, event_type) "
                "VALUES (:job_id, 'running|queued', 'cancelled', 'collapsed_patient_single_flight')"
            ),
            [{"job_id": job_id} for job_id in collapsed],
        )
    op.create_index(
        _INDEX,
        _TABLE,
        ["clinic_id", "patient_id"],
        unique=True,
        postgresql_where=text(_PREDICATE),
        sqlite_where=text(_PREDICATE),
    )


def downgrade() -> None:
    bind = op.get_bind()
    if _has_index(bind):
        op.drop_index(_INDEX, table_name=_TABLE)
