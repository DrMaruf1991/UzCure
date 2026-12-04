"""v1094: per-stage LLM attribution on the plan-generation job row (RC-46).

`spend_ledger.totals()` now returns a `by_stage` breakdown -- calls, tokens,
latency and cost per generation stage -- but `job_repo.record_usage` could only
write four scalar columns, so the breakdown was computed and then dropped at the
persistence boundary. Proven live on 2026-08-31: job 9507164c ran to
`needs_clinician_input` in 138s and its row carried totals with no attribution,
which is why an external audit had to reconstruct claim-grounding cost from
container logs.

NOT encrypted, deliberately. The payload is stage names, counts, milliseconds
and dollars -- no patient data, no prompt text, no clinical content. Storing it
in plaintext JSON is what makes it aggregatable ("which stage costs the most
across all failed uz-Cyrl runs") without decrypting a clinical column.

Additive and nullable: existing rows stay valid and no backfill is required.

Revision ID: v1094_plan_job_stage_usage
Revises: v1093_plan_job_failure_trace
Create Date: 2026-08-31
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "v1094_plan_job_stage_usage"
down_revision = "v1093_plan_job_failure_trace"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("plan_generation_jobs") as batch:
        batch.add_column(
            sa.Column("stage_usage_json", sa.JSON(), nullable=True)
        )


def downgrade() -> None:
    with op.batch_alter_table("plan_generation_jobs") as batch:
        batch.drop_column("stage_usage_json")
