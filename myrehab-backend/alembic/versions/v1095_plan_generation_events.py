"""Atomic state/event ledger for plan generation (v1.1 §2 + Hardening Addendum).

Revision ID: v1095_plan_generation_events
Revises: v1094_plan_job_stage_usage

The Addendum requires generation state changes and their event records to be
committed atomically in one PostgreSQL transaction. `plan_generation_jobs`
holds only current state and `plan_generation_episodes` is an attempt
container; neither is a from→to transition trail. Every transition writer in
SqlJobRepo now appends a row here inside its own transaction, so the trail
can never disagree with the state that was actually committed.

Append-only by design. Ordering per job is (job_id, id); a per-job sequence
counter was rejected because its cross-process coordination failure modes
(lost transition or stall) are worse than deriving order from a bigserial.
"""

from alembic import op
import sqlalchemy as sa

revision = "v1095_plan_generation_events"
down_revision = "v1094_plan_job_stage_usage"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "plan_generation_events",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("job_id", sa.String(length=64), nullable=False),
        sa.Column("from_state", sa.String(length=32), nullable=False),
        sa.Column("to_state", sa.String(length=32), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=True),
        sa.Column(
            "at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("meta", sa.JSON(), nullable=True),
    )
    op.create_index(
        "ix_plan_generation_events_job",
        "plan_generation_events",
        ["job_id", "id"],
    )


def downgrade() -> None:
    op.drop_index("ix_plan_generation_events_job", table_name="plan_generation_events")
    op.drop_table("plan_generation_events")
