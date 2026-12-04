"""v994_notification_patient_id — add patient_id column to notifications.

patient_id was previously extracted at read-time from template_params JSONB.
Adding a dedicated FK column enables DB-level filtering and proper indexing.
Nullable — existing rows have no patient_id; new rows populated by the router.
"""
from alembic import op
import sqlalchemy as sa

revision = "v994_notification_patient_id"
down_revision = "v993_widen_evidence_level_cebm"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "notifications",
        sa.Column(
            "patient_id",
            sa.Integer(),
            sa.ForeignKey("patients.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_notifications_patient_id",
        "notifications",
        ["patient_id"],
        postgresql_where=sa.text("patient_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_notifications_patient_id", table_name="notifications")
    op.drop_column("notifications", "patient_id")
