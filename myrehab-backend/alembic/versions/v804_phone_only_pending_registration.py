"""v804: make pending registrations phone-only

Revision ID: v804_phone_only_pending_reg
Revises: v803_two_step_registration
Create Date: 2026-03-19
"""

from alembic import op
import sqlalchemy as sa


revision = "v804_phone_only_pending_reg"
down_revision = "v803_two_step_registration"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {col["name"] for col in inspector.get_columns("pending_registrations")}

    if "email" in columns:
        indexes = {idx["name"] for idx in inspector.get_indexes("pending_registrations")}
        if "ix_pending_registrations_email" in indexes:
            op.drop_index("ix_pending_registrations_email", table_name="pending_registrations")
        op.drop_column("pending_registrations", "email")

    if "method" in columns:
        op.drop_column("pending_registrations", "method")

    # Remove legacy email-based pending rows before enforcing NOT NULL on phone.
    op.execute(sa.text("DELETE FROM pending_registrations WHERE phone IS NULL"))
    op.alter_column("pending_registrations", "phone", existing_type=sa.String(length=20), nullable=False)


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {col["name"] for col in inspector.get_columns("pending_registrations")}

    if "email" not in columns:
        op.add_column("pending_registrations", sa.Column("email", sa.String(length=255), nullable=True))
        op.create_index("ix_pending_registrations_email", "pending_registrations", ["email"], unique=False)

    if "method" not in columns:
        op.add_column("pending_registrations", sa.Column("method", sa.String(length=16), nullable=False, server_default="phone"))

    op.alter_column("pending_registrations", "phone", existing_type=sa.String(length=20), nullable=True)

