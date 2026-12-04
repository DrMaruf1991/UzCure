"""v1050: a failed plan generation must state its own technical cause.

`error_message` is doctor-facing and deliberately generic. Every LLM failure is
wrapped as `raise LLMUpstreamError(...) from e`, so the real cause survived only
in a container log line that is unreachable on this App Service (the log stream
serves Kudu traces, not the app container's stdout). `error_detail` carries the
flattened `raise ... from ...` chain for operators.

PHI-safe: exception type names plus truncated SDK messages, never case history.

Revision ID: v1050_plan_job_error_detail
Revises: v1049_plan_job_restart_durability
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "v1050_plan_job_error_detail"
down_revision = "v1049_plan_job_restart_durability"
branch_labels = None
depends_on = None

_TABLE = "plan_generation_jobs"


def _columns() -> set[str]:
    inspector = sa.inspect(op.get_bind())
    if _TABLE not in inspector.get_table_names():
        return set()
    return {c["name"] for c in inspector.get_columns(_TABLE)}


def upgrade() -> None:
    cols = _columns()
    if cols and "error_detail" not in cols:
        op.add_column(_TABLE, sa.Column("error_detail", sa.Text(), nullable=True))


def downgrade() -> None:
    if "error_detail" in _columns():
        op.drop_column(_TABLE, "error_detail")
