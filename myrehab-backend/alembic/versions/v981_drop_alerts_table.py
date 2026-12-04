"""v981_drop_alerts_table — final removal of the legacy alerts table.

Phase 10 wrap-up. The Alert model + every reader/writer has migrated to
Notification (with `is_resolved` / `acknowledged_*` / `resolved_*` columns
from v978 and the v979/v980 backfill ensuring zero data loss).

Drop strategy: single statement, transactional. The backfill already
preserved every row inside notifications with `reference_type='alert_legacy'`
so downgrade is meaningless (it would need a separate re-population from
notifications, which is out of scope).

Downgrade: re-creates the bare table shape so the SQLAlchemy autogenerate
contract stays consistent; rows are NOT restored.
"""
from alembic import op
import sqlalchemy as sa


revision = "v981_drop_alerts_table"
down_revision = "v980_alerts_orphan_backfill"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index("ix_alerts_patient_resolved_created", table_name="alerts")
    op.drop_index("ix_alerts_patient_resolved_type", table_name="alerts")
    op.drop_table("alerts")


def downgrade() -> None:
    op.create_table(
        "alerts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("patient_id", sa.Integer(), sa.ForeignKey("patients.id"), nullable=False),
        sa.Column("type", sa.String(50), nullable=False),
        sa.Column("severity", sa.String(20), server_default="medium"),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("is_resolved", sa.Boolean(), server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        sa.Column("acknowledged_at", sa.DateTime(), nullable=True),
        sa.Column(
            "acknowledged_by",
            sa.Integer(),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.Column(
            "resolved_by",
            sa.Integer(),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_alerts_patient_resolved_created",
        "alerts",
        ["patient_id", "is_resolved", "created_at"],
    )
    op.create_index(
        "ix_alerts_patient_resolved_type",
        "alerts",
        ["patient_id", "is_resolved", "type"],
    )
