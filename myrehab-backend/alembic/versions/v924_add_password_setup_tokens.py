"""v924: Add password_setup_tokens table

Patient accounts created by doctors have hashed_password='!PENDING_REGISTRATION'.
This table stores one-time tokens sent via SMS so patients can set their own password
securely without ever receiving a temporary password in plaintext.

Revision ID: v924_add_password_setup_tokens
Revises: v923_drop_user_email
Create Date: 2026-04-25
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision: str = "v924_add_password_setup_tokens"
down_revision: Union[str, None] = "v923_drop_user_email"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())

    if "password_setup_tokens" in tables:
        return

    op.create_table(
        "password_setup_tokens",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("token", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("is_used", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("used_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_password_setup_tokens_id", "password_setup_tokens", ["id"])
    op.create_index("ix_password_setup_tokens_token", "password_setup_tokens", ["token"], unique=True)
    op.create_index("ix_password_setup_tokens_user_id", "password_setup_tokens", ["user_id"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())

    if "password_setup_tokens" not in tables:
        return

    op.drop_index("ix_password_setup_tokens_user_id", table_name="password_setup_tokens")
    op.drop_index("ix_password_setup_tokens_token", table_name="password_setup_tokens")
    op.drop_index("ix_password_setup_tokens_id", table_name="password_setup_tokens")
    op.drop_table("password_setup_tokens")
