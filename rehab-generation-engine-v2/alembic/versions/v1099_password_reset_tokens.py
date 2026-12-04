"""Add short-lived, single-use password reset proofs.

Revision ID: v1099_password_reset_tokens
Revises: v1098_generation_trace_identity

OTP verification and password replacement are separate API steps.  The raw
proof returned by the verification step is never stored; only its SHA-256 hash
is persisted here.  ``used_at`` makes the proof one-time, and the endpoint
locks the row while consuming it so concurrent reset attempts cannot both win.
"""

from alembic import op
import sqlalchemy as sa


revision = "v1099_password_reset_tokens"
down_revision = "v1098_generation_trace_identity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "password_reset_tokens",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash", name="uq_password_reset_tokens_token_hash"),
    )
    op.create_index(
        "ix_password_reset_tokens_user_id",
        "password_reset_tokens",
        ["user_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_password_reset_tokens_user_id", table_name="password_reset_tokens")
    op.drop_table("password_reset_tokens")
