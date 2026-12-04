"""v935: provider_credit_topups — admin-set top-up record per LLM provider.

Single row per provider (`provider` is unique). Admin overwrites `amount_usd`
after each Plans & Billing payment. The AI Metrics dashboard computes:
    balance_usd = amount_usd - live spent (from llm_usage_log)

Autogenerate captured unrelated drift on `users` and other tables; this file
intentionally only ships the new table to avoid destructive ALTERs on
production. Drift will be addressed in its own migration.

Revision ID: v935_provider_credit_topups
Revises: v934_caregiver_obs_assist
Create Date: 2026-05-04
"""
from alembic import op
import sqlalchemy as sa


revision = "v935_provider_credit_topups"
down_revision = "v934_caregiver_obs_assist"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "provider_credit_topups",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("amount_usd", sa.Float(), nullable=False, server_default="0"),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("set_by_user_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
    )
    op.create_index(
        "ix_provider_credit_topups_provider",
        "provider_credit_topups",
        ["provider"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_provider_credit_topups_provider",
        table_name="provider_credit_topups",
    )
    op.drop_table("provider_credit_topups")
