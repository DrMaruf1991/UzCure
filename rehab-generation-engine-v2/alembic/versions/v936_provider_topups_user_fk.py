"""v936: add FK from provider_credit_topups.set_by_user_id to users.id (ondelete SET NULL).

v935 created the table without a FK; orphaned references would survive a
user delete and confuse the audit trail. This migration adds the constraint
without touching existing rows.

Revision ID: v936_provider_topups_user_fk
Revises: v935_provider_credit_topups
Create Date: 2026-05-05
"""
from alembic import op


revision = "v936_provider_topups_user_fk"
down_revision = "v935_provider_credit_topups"
branch_labels = None
depends_on = None


_FK_NAME = "fk_provider_credit_topups_set_by_user_id_users"


def upgrade() -> None:
    op.create_foreign_key(
        _FK_NAME,
        source_table="provider_credit_topups",
        referent_table="users",
        local_cols=["set_by_user_id"],
        remote_cols=["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        _FK_NAME,
        "provider_credit_topups",
        type_="foreignkey",
    )
