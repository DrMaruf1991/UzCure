"""v836: add mdt_meetings.duration_minutes, started_at, ended_at, invited_user_ids.

Revision ID: v836_mdt_meeting_invites
Revises: 38a4091d52aa
Create Date: 2026-04-18

The MDT meeting row previously only had ``meeting_date`` (scheduled start).
Clients needed to show "in progress for 12m" and "ran 45m" — which we
couldn't compute without explicit status-transition timestamps. At the
same time the POST /meetings endpoint is gaining an invitee list so the
server can push Notifications to each invited doctor and the patient.

Additive-only migration: all four columns are nullable and have safe
downgrade paths. Existing rows keep working since we read the new fields
only when they are populated.

Chained off ``38a4091d52aa`` (the prior head of the mdt_meetings recording
fields branch) rather than v834 so we extend the branch linearly instead
of forking it.
"""

from alembic import op
import sqlalchemy as sa


revision = "v836_mdt_meeting_invites"
down_revision = "38a4091d52aa"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if table not in inspector.get_table_names():
        return False
    return any(col["name"] == column for col in inspector.get_columns(table))


def upgrade() -> None:
    if not _has_column("mdt_meetings", "duration_minutes"):
        op.add_column(
            "mdt_meetings",
            sa.Column("duration_minutes", sa.Integer(), nullable=True),
        )
    if not _has_column("mdt_meetings", "started_at"):
        op.add_column(
            "mdt_meetings",
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        )
    if not _has_column("mdt_meetings", "ended_at"):
        op.add_column(
            "mdt_meetings",
            sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        )
    if not _has_column("mdt_meetings", "invited_user_ids"):
        op.add_column(
            "mdt_meetings",
            sa.Column("invited_user_ids", sa.JSON(), nullable=True),
        )


def downgrade() -> None:
    if _has_column("mdt_meetings", "invited_user_ids"):
        op.drop_column("mdt_meetings", "invited_user_ids")
    if _has_column("mdt_meetings", "ended_at"):
        op.drop_column("mdt_meetings", "ended_at")
    if _has_column("mdt_meetings", "started_at"):
        op.drop_column("mdt_meetings", "started_at")
    if _has_column("mdt_meetings", "duration_minutes"):
        op.drop_column("mdt_meetings", "duration_minutes")
