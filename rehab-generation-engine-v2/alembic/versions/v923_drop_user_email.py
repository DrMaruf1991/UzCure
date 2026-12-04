"""v923: Drop email columns tied to the legacy user-email flow

Users are now fully phone-based. This migration removes:
  - users.email (unique-indexed)
  - users.email_verified
  - invite_tokens.patient_email (was never written — stale)

Revision ID: v923_drop_user_email
Revises: v922_merge_all_heads
Create Date: 2026-04-24
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision: str = "v923_drop_user_email"
down_revision: Union[str, None] = "v922_merge_all_heads"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())

    if "users" in tables:
        columns = {c["name"] for c in inspector.get_columns("users")}
        indexes = {ix["name"] for ix in inspector.get_indexes("users")}

        if "ix_users_email" in indexes:
            op.drop_index("ix_users_email", table_name="users")

        if "email" in columns:
            op.drop_column("users", "email")

        if "email_verified" in columns:
            op.drop_column("users", "email_verified")

    if "invite_tokens" in tables:
        invite_columns = {c["name"] for c in inspector.get_columns("invite_tokens")}
        if "patient_email" in invite_columns:
            op.drop_column("invite_tokens", "patient_email")


def downgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())

    if "users" in tables:
        columns = {c["name"] for c in inspector.get_columns("users")}

        if "email" not in columns:
            op.add_column(
                "users",
                sa.Column("email", sa.String(length=255), nullable=True),
            )
            op.create_index(
                "ix_users_email", "users", ["email"], unique=True
            )

        if "email_verified" not in columns:
            op.add_column(
                "users",
                sa.Column(
                    "email_verified",
                    sa.Boolean(),
                    nullable=False,
                    server_default=sa.text("false"),
                ),
            )

    if "invite_tokens" in tables:
        invite_columns = {c["name"] for c in inspector.get_columns("invite_tokens")}
        if "patient_email" not in invite_columns:
            op.add_column(
                "invite_tokens",
                sa.Column("patient_email", sa.String(length=255), nullable=True),
            )
