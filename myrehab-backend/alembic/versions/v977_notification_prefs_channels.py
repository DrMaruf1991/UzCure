"""v977_notification_prefs_channels — add web/mobile push toggles + bundle + daily cap.

The doctor notification UX overhaul exposes new channel controls in the
settings page and enforces a daily push cap (critical events bypass).
Existing rows default to "enabled" for both push channels so behavior is
backwards-compatible for anyone who has not opened settings yet.

Added columns on `notification_preferences`:
  - push_web         BOOL NOT NULL DEFAULT TRUE   — browser FCM Web push
  - push_mobile      BOOL NOT NULL DEFAULT TRUE   — FCM/APNS native push
  - bundle_per_patient BOOL NOT NULL DEFAULT TRUE — group multi-event streams
  - daily_push_cap   INT  NOT NULL DEFAULT 15     — non-critical cap per 24h

Downgrade drops the columns. No data lost — push behavior reverts to
"always on" for both channels.
"""
from alembic import op
import sqlalchemy as sa


revision = "v977_notification_prefs_channels"
down_revision = "v976_notifications_priority_check"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "notification_preferences",
        sa.Column("push_web", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column(
        "notification_preferences",
        sa.Column("push_mobile", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column(
        "notification_preferences",
        sa.Column(
            "bundle_per_patient",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
    )
    op.add_column(
        "notification_preferences",
        sa.Column(
            "daily_push_cap",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("15"),
        ),
    )


def downgrade() -> None:
    op.drop_column("notification_preferences", "daily_push_cap")
    op.drop_column("notification_preferences", "bundle_per_patient")
    op.drop_column("notification_preferences", "push_mobile")
    op.drop_column("notification_preferences", "push_web")
