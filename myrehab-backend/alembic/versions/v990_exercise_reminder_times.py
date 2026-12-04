"""v990_exercise_reminder_times — patient-chosen exercise nudge times.

Adds two nullable time columns on notification_preferences so a patient can
pick up to two daily moments to be reminded about their exercises. Unlike
medication slots there is no take-window: these only decide WHEN the grouped
"you have N exercises" nudge fires; completion stays open all day.

Both NULL by default (no reminder). Not clinic-scoped — notification_preferences
is user-keyed (one row per user).
"""
from alembic import op
import sqlalchemy as sa


revision = "v990_exercise_reminder_times"
down_revision = "v989_otp_attempts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "notification_preferences",
        sa.Column("exercise_reminder_time_1", sa.Time(), nullable=True),
    )
    op.add_column(
        "notification_preferences",
        sa.Column("exercise_reminder_time_2", sa.Time(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("notification_preferences", "exercise_reminder_time_2")
    op.drop_column("notification_preferences", "exercise_reminder_time_1")
