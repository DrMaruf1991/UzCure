"""Bind historical technical settlement events to privileged SQL writers."""

import sqlalchemy as sa

from alembic import op

revision = "v1149_settlement_authority"
down_revision = "v1148_paid_call_reservation_identity"
branch_labels = None
depends_on = None


def upgrade():
    from app.db.settlement_authority import install_generation_settlement_authority

    # Existing events remain unattested. Never manufacture operator authority.
    op.add_column(
        "plan_generation_events", sa.Column("settlement_db_role", sa.String(63), nullable=True)
    )
    op.add_column(
        "plan_generation_events", sa.Column("settlement_session_role", sa.String(63), nullable=True)
    )
    install_generation_settlement_authority(op.get_bind())


def downgrade():
    from app.db.settlement_authority import remove_generation_settlement_authority

    remove_generation_settlement_authority(op.get_bind())
    op.drop_column("plan_generation_events", "settlement_session_role")
    op.drop_column("plan_generation_events", "settlement_db_role")
