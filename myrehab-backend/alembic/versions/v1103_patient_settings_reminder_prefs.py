"""Two columns the mobile settings screen needs before it can save anything.

Revision ID: v1103_patient_settings_reminder_prefs
Revises: v1102_merge_password_reset_evidence_scope

The "Sozlamalar" screen offers three reminder toggles. Two of them had nothing
to write to:

  * Medicine reminders. `medication_reminder` / `medication_missed` carry no
    `mute_key` and are absent from `_patient_push_allowed`, so the toggle was a
    no-op in both directions -- there is no column that silences a dose nudge.
    `task_reminders` is NOT it: that gates exercise/task nudges, and reusing it
    would mean turning off exercise reminders also stopped medication reminders.

  * Morning check-in. No column, no job, no notification type existed.
    `checkin_reminder_time` follows the `exercise_reminder_time_1/2` idiom
    already on this table: NULL means the slot is off, so the enabled flag and
    the clock are one column rather than two that can disagree.

BACKFILL IS DELIBERATELY NULL, NOT 07:00
----------------------------------------
07:00 is the time the screen proposes, not a time any existing patient asked
for. Backfilling it would switch on a brand-new daily push for every patient
already enrolled, from a migration none of them saw. The endpoint reports
`{"enabled": false, "time": "07:00"}` for a NULL row so the screen still has a
clock to display, and the first PATCH that flips the toggle stores it.

`medication_reminders` defaults TRUE because it silences an existing behaviour:
patients receive dose reminders today, and a migration must not mute a
medication nudge for anyone.

Both adds are nullable or carry a server_default, so neither rewrites the table.
"""

from alembic import op
import sqlalchemy as sa


revision = "v1103_patient_settings_reminder_prefs"
down_revision = "v1102_merge_password_reset_evidence_scope"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "notification_preferences",
        sa.Column(
            "medication_reminders",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
    )
    op.add_column(
        "notification_preferences",
        sa.Column("checkin_reminder_time", sa.Time(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("notification_preferences", "checkin_reminder_time")
    op.drop_column("notification_preferences", "medication_reminders")
