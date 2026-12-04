"""v1049: plan-generation jobs state their own liveness (restart durability).

Adds worker_id / heartbeat_at / attempt_count to plan_generation_jobs so an
interrupted generation can be RESUMED by the next process instead of tombstoned,
and so "is this job alive?" is answered by evidence (a heartbeat) rather than by
assuming single-instance startup timing.

Column-guarded: safe to run against a database where a previous partial deploy
already added some of these.

Revision ID: v1049_plan_job_restart_durability
Revises: v1048_rehab_session_plan_lineage
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "v1049_plan_job_restart_durability"
down_revision = "v1048_rehab_session_plan_lineage"
branch_labels = None
depends_on = None

_TABLE = "plan_generation_jobs"


def _existing_columns() -> set[str]:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if _TABLE not in inspector.get_table_names():
        return set()
    return {c["name"] for c in inspector.get_columns(_TABLE)}


def _existing_indexes() -> set[str]:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if _TABLE not in inspector.get_table_names():
        return set()
    return {i["name"] for i in inspector.get_indexes(_TABLE)}


def upgrade() -> None:
    cols = _existing_columns()
    if not cols:
        # Table not created yet on this database; the model + create_missing_tables
        # will build it with these columns already present.
        return

    if "worker_id" not in cols:
        op.add_column(_TABLE, sa.Column("worker_id", sa.String(length=64), nullable=True))
    if "heartbeat_at" not in cols:
        op.add_column(_TABLE, sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True))
    if "attempt_count" not in cols:
        op.add_column(
            _TABLE,
            sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        )

    idx = _existing_indexes()
    if "ix_plan_generation_jobs_worker_id" not in idx:
        op.create_index("ix_plan_generation_jobs_worker_id", _TABLE, ["worker_id"])
    if "ix_plan_generation_jobs_heartbeat_at" not in idx:
        op.create_index("ix_plan_generation_jobs_heartbeat_at", _TABLE, ["heartbeat_at"])

    # Rows that predate this migration have attempt_count = 0 and no heartbeat.
    # A pre-terminal one is by definition an orphan from the pre-durability era:
    # leaving attempt_count at 0 lets recovery resume it once, which is correct.


def downgrade() -> None:
    idx = _existing_indexes()
    if "ix_plan_generation_jobs_heartbeat_at" in idx:
        op.drop_index("ix_plan_generation_jobs_heartbeat_at", table_name=_TABLE)
    if "ix_plan_generation_jobs_worker_id" in idx:
        op.drop_index("ix_plan_generation_jobs_worker_id", table_name=_TABLE)

    cols = _existing_columns()
    for name in ("attempt_count", "heartbeat_at", "worker_id"):
        if name in cols:
            op.drop_column(_TABLE, name)
