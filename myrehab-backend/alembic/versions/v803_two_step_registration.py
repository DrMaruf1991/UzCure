"""v803: add pending_registrations table for two-step registration flow

Revision ID: v803_two_step_registration
Revises: 3059283a65eb
Create Date: 2026-03-19
"""

from alembic import op
import sqlalchemy as sa


revision = "v803_two_step_registration"
down_revision = "3059283a65eb"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    user_columns = {col["name"] for col in inspector.get_columns("users")}
    if "email_verified" not in user_columns:
        op.add_column(
            "users",
            sa.Column("email_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        )

    if "phone_otp_hash" in user_columns:
        op.drop_column("users", "phone_otp_hash")
    if "phone_otp_expires_at" in user_columns:
        op.drop_column("users", "phone_otp_expires_at")
    if "phone_otp_attempts" in user_columns:
        op.drop_column("users", "phone_otp_attempts")

    op.create_table(
        "pending_registrations",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("method", sa.String(length=16), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=True),
        sa.Column("phone", sa.String(length=20), nullable=True),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("full_name", sa.String(length=100), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("otp_hash", sa.String(length=64), nullable=False),
        sa.Column("otp_expires_at", sa.DateTime(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("verified_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_pending_registrations_email", "pending_registrations", ["email"], unique=False)
    op.create_index("ix_pending_registrations_phone", "pending_registrations", ["phone"], unique=False)


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    op.drop_index("ix_pending_registrations_phone", table_name="pending_registrations")
    op.drop_index("ix_pending_registrations_email", table_name="pending_registrations")
    op.drop_table("pending_registrations")
    user_columns = {col["name"] for col in inspector.get_columns("users")}
    if "phone_otp_hash" not in user_columns:
        op.add_column("users", sa.Column("phone_otp_hash", sa.String(length=255), nullable=True))
    if "phone_otp_expires_at" not in user_columns:
        op.add_column("users", sa.Column("phone_otp_expires_at", sa.DateTime(), nullable=True))
    if "phone_otp_attempts" not in user_columns:
        op.add_column("users", sa.Column("phone_otp_attempts", sa.Integer(), nullable=False, server_default="0"))
    if "email_verified" in user_columns:
        op.drop_column("users", "email_verified")

