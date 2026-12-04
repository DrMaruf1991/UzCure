"""v1033: server-enforced idempotency for in-flight plan generations.

The enqueue endpoint deduplicated only when the client sent an Idempotency-Key,
and the generate call-site never sends one — so two identical submits (a double
click, or the frontend's enqueue-retry after a lost 202) each started a full
Opus generation and were both billed (the live dump showed a pair fired 0.9 s
apart, both succeeded). This adds a partial UNIQUE index so at most ONE queued|
running job can exist per (doctor_id, clinic_id, request_hash); the second
concurrent insert collides at the DB layer and the route returns the existing
job instead of billing again.

Terminal jobs (succeeded|failed|cancelled) are OUTSIDE the predicate, so a
doctor can still deliberately re-generate the same input after the first
attempt finishes — the index only collapses genuine in-flight duplicates.

Idempotent + populated-table-safe: any pre-existing in-flight duplicates are
collapsed (newest kept) before the index is created; the index is only created
if absent. Postgres uses a partial unique index; SQLite (tests) uses the same
partial predicate.

Revision ID: v1033_plan_job_inflight_idempotency
Revises: v1032_drop_orphan_tables
Create Date: 2026-07-13
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import inspect, text

revision = "v1033_plan_job_inflight_idempotency"
down_revision = "v1032_drop_orphan_tables"
branch_labels = None
depends_on = None

_TABLE = "plan_generation_jobs"
_INDEX = "uq_plan_job_inflight_hash"
_PREDICATE = "status IN ('queued', 'running')"


def _has_index(bind) -> bool:
    return any(ix.get("name") == _INDEX for ix in inspect(bind).get_indexes(_TABLE))


def upgrade() -> None:
    bind = op.get_bind()
    if _TABLE not in inspect(bind).get_table_names():
        return
    if _has_index(bind):
        return

    # Collapse any pre-existing in-flight duplicates so the unique index can be
    # created on a table that may already carry racing rows. Keep the newest
    # (max created_at, then id) per (doctor_id, clinic_id, request_hash) among
    # queued|running rows; mark the losers cancelled so the plan lifecycle stays
    # valid (they are never resurrected — the winner carries the generation).
    dialect = bind.dialect.name
    if dialect == "postgresql":
        bind.execute(
            text(
                """
                UPDATE plan_generation_jobs a
                SET status = 'cancelled',
                    cancellation_reason = 'collapsed_inflight_duplicate_v1033',
                    completed_at = now()
                FROM plan_generation_jobs b
                WHERE a.doctor_id = b.doctor_id
                  AND a.clinic_id = b.clinic_id
                  AND a.request_hash = b.request_hash
                  AND a.status IN ('queued', 'running')
                  AND b.status IN ('queued', 'running')
                  AND (a.created_at, a.id) < (b.created_at, b.id)
                """
            )
        )
        op.create_index(
            _INDEX,
            _TABLE,
            ["doctor_id", "clinic_id", "request_hash"],
            unique=True,
            postgresql_where=text(_PREDICATE),
        )
    else:
        # SQLite (tests / local): collapse via correlated subquery, then create
        # the same partial unique index.
        bind.execute(
            text(
                """
                UPDATE plan_generation_jobs
                SET status = 'cancelled',
                    cancellation_reason = 'collapsed_inflight_duplicate_v1033'
                WHERE status IN ('queued', 'running')
                  AND id NOT IN (
                    SELECT id FROM plan_generation_jobs p
                    WHERE p.status IN ('queued', 'running')
                      AND p.created_at = (
                        SELECT MAX(q.created_at) FROM plan_generation_jobs q
                        WHERE q.doctor_id = p.doctor_id
                          AND q.clinic_id = p.clinic_id
                          AND q.request_hash = p.request_hash
                          AND q.status IN ('queued', 'running')
                      )
                  )
                """
            )
        )
        op.create_index(
            _INDEX,
            _TABLE,
            ["doctor_id", "clinic_id", "request_hash"],
            unique=True,
            sqlite_where=text(_PREDICATE),
        )


def downgrade() -> None:
    bind = op.get_bind()
    if _TABLE in inspect(bind).get_table_names() and _has_index(bind):
        op.drop_index(_INDEX, table_name=_TABLE)
