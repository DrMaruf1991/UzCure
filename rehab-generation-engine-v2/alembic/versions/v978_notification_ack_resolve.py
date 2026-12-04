"""v978_notification_ack_resolve — acknowledgement + resolution columns on notifications.

Phase 10 (Full Alert → Notification consolidation): the legacy `alerts`
table tracks a clinical workflow (doctor acknowledges → resolves) that the
unified notifications table never modelled. Adding the columns here is the
prerequisite for the v979 backfill — it must succeed before any alert row
can be copied across.

Added columns on `notifications`:
  - is_resolved      BOOL NOT NULL DEFAULT FALSE
  - acknowledged_at  TIMESTAMPTZ NULL
  - acknowledged_by  INTEGER FK users(id) NULL
  - resolved_at      TIMESTAMPTZ NULL
  - resolved_by      INTEGER FK users(id) NULL

Plus a partial index on `(user_id, is_resolved, created_at DESC)
WHERE is_resolved = FALSE` so the doctor inbox query "unresolved alerts"
hits an index-only scan.

Downgrade drops the columns; no data lost (alerts table is the source of
truth until v980 drop).
"""
from alembic import op
import sqlalchemy as sa


revision = "v978_notification_ack_resolve"
down_revision = "v977_notification_prefs_channels"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "notifications",
        sa.Column("is_resolved", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "notifications",
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "notifications",
        sa.Column(
            "acknowledged_by",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column(
        "notifications",
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "notifications",
        sa.Column(
            "resolved_by",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_notifications_acknowledged_by",
        "notifications",
        ["acknowledged_by"],
    )
    op.create_index(
        "ix_notifications_resolved_by",
        "notifications",
        ["resolved_by"],
    )
    # Partial index for the "unresolved doctor alerts" pill query.
    op.execute(
        """
        CREATE INDEX ix_notifications_user_unresolved
        ON notifications (user_id, created_at DESC)
        WHERE is_resolved = FALSE
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_notifications_user_unresolved")
    op.drop_index("ix_notifications_resolved_by", table_name="notifications")
    op.drop_index("ix_notifications_acknowledged_by", table_name="notifications")
    op.drop_column("notifications", "resolved_by")
    op.drop_column("notifications", "resolved_at")
    op.drop_column("notifications", "acknowledged_by")
    op.drop_column("notifications", "acknowledged_at")
    op.drop_column("notifications", "is_resolved")
