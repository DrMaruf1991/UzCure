"""v1099: write-ahead model-call ledger and job linkage on usage rows (G0).

Two gaps the 2026-09-01..02 production ledger proved (audit C-C5, C-C6):

* `llm_usage_logs` had no `job_id`, so per-call rows could not be joined to
  the generation that paid for them; the audit's freeze found `join_key=None`.
* every accounting boundary ran only after a response existed, so the 14
  failures that died on a timed-out or truncated call were billed by the
  provider and recorded nowhere.

`plan_generation_calls` is inserted BEFORE each call (`outcome='pending'`)
and finalised in `finally`. It also carries the encrypted request/response
artifacts that make a generation replayable offline (spec §31), keyed by
`prompt_sha` so the replay provider never decrypts anything.

Additive and nullable; the downgrade is exact.

Revision ID: v1099_plan_generation_calls
Revises: v1098_generation_trace_identity
Create Date: 2026-09-03
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "v1099_plan_generation_calls"
down_revision = "v1098_generation_trace_identity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "plan_generation_calls",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            primary_key=True,
            autoincrement=True,
        ),
        sa.Column("job_id", sa.String(length=36), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("stage", sa.String(length=40), nullable=False),
        sa.Column("call_index", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=20), nullable=True),
        sa.Column("model", sa.String(length=80), nullable=True),
        sa.Column("routing_tier", sa.String(length=16), nullable=True),
        sa.Column("reasoning_effort", sa.String(length=16), nullable=True),
        sa.Column("deadline_s", sa.Integer(), nullable=True),
        sa.Column("max_output_tokens", sa.Integer(), nullable=True),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "outcome", sa.String(length=16), nullable=False, server_default=sa.text("'pending'")
        ),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("cached_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("reasoning_tokens", sa.Integer(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("estimated_cost_usd", sa.Numeric(10, 6), nullable=True),
        sa.Column("error_class", sa.String(length=80), nullable=True),
        sa.Column("prompt_sha", sa.String(length=64), nullable=True),
        sa.Column("request_json", sa.LargeBinary(), nullable=True),
        sa.Column("response_json", sa.LargeBinary(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
    )
    op.create_index("ix_plan_generation_calls_job_id", "plan_generation_calls", ["job_id"])
    op.create_index(
        "ix_plan_calls_job_attempt_index",
        "plan_generation_calls",
        ["job_id", "attempt_no", "call_index"],
    )
    op.create_index("ix_plan_calls_prompt_sha", "plan_generation_calls", ["prompt_sha"])

    with op.batch_alter_table("llm_usage_logs") as batch:
        batch.add_column(sa.Column("job_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("attempt_no", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("stage", sa.String(length=40), nullable=True))
        batch.add_column(sa.Column("outcome", sa.String(length=16), nullable=True))
    op.create_index("ix_llm_usage_logs_job_id", "llm_usage_logs", ["job_id"])


def downgrade() -> None:
    op.drop_index("ix_llm_usage_logs_job_id", table_name="llm_usage_logs")
    with op.batch_alter_table("llm_usage_logs") as batch:
        batch.drop_column("outcome")
        batch.drop_column("stage")
        batch.drop_column("attempt_no")
        batch.drop_column("job_id")
    op.drop_index("ix_plan_calls_prompt_sha", table_name="plan_generation_calls")
    op.drop_index("ix_plan_calls_job_attempt_index", table_name="plan_generation_calls")
    op.drop_index("ix_plan_generation_calls_job_id", table_name="plan_generation_calls")
    op.drop_table("plan_generation_calls")
