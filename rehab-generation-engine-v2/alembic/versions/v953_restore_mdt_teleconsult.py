"""v953: restore MDT + teleconsult tables (reversed v952 over-drop).

Decision reversal: MDT collaboration + teleconsultation are LIVE features.
v952 dropped them under the wrong assumption that they were dead. This
migration recreates the original schemas (matching `app/models/mdt.py` and
`app/models/teleconsultation.py` ORM definitions). Data lost during the
v952 drop is not recoverable; in dev these tables were empty.

Pilot studies + empty drug reference tables stay dropped (confirmed dead).

Revision ID: v953_restore_mdt_teleconsult
Revises: v952_drop_unused_features
Create Date: 2026-05-05
"""
import sqlalchemy as sa
from alembic import op


revision = "v953_restore_mdt_teleconsult"
down_revision = "v952_drop_unused_features"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing = set(inspector.get_table_names())

    # v952 downgrade left placeholder tables. Drop them so we can recreate the
    # real schema. Order: children first.
    placeholders = (
        "mdt_chat_message_reads",
        "mdt_chat_messages",
        "mdt_notes",
        "mdt_members",
        "mdt_meetings",
        "mdt_teams",
        "teleconsult_reminders",
        "teleconsult_sessions",
        "teleconsult_availability",
    )
    for tbl in placeholders:
        if tbl in existing:
            op.drop_table(tbl)

    # ── MDT teams ───────────────────────────────────────────────────────
    op.create_table(
        "mdt_teams",
        sa.Column("id", sa.Integer(), primary_key=True, index=True),
        sa.Column(
            "patient_id",
            sa.Integer(),
            sa.ForeignKey("patients.id", ondelete="SET NULL"),
            nullable=False,
            index=True,
        ),
        sa.Column("team_name", sa.String(length=200), nullable=True),
        sa.Column(
            "lead_doctor_id",
            sa.Integer(),
            sa.ForeignKey("users.id"),
            nullable=False,
            index=True,
        ),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
    )

    # ── MDT members ─────────────────────────────────────────────────────
    op.create_table(
        "mdt_members",
        sa.Column("id", sa.Integer(), primary_key=True, index=True),
        sa.Column(
            "team_id",
            sa.Integer(),
            sa.ForeignKey("mdt_teams.id", ondelete="SET NULL"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id"),
            nullable=True,
            index=True,
        ),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("role", sa.String(length=100), nullable=False),
        sa.Column("specialty", sa.String(length=100), nullable=True),
        sa.Column("email", sa.String(length=255), nullable=True),
        sa.Column("phone", sa.String(length=50), nullable=True),
        sa.Column("is_external", sa.Boolean(), server_default=sa.text("false")),
        sa.Column("external_organization", sa.String(length=200), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true")),
        sa.Column(
            "joined_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
    )

    # ── MDT meetings ────────────────────────────────────────────────────
    op.create_table(
        "mdt_meetings",
        sa.Column("id", sa.Integer(), primary_key=True, index=True),
        sa.Column(
            "team_id",
            sa.Integer(),
            sa.ForeignKey("mdt_teams.id", ondelete="SET NULL"),
            nullable=False,
            index=True,
        ),
        sa.Column("meeting_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "meeting_type", sa.String(length=50), server_default="regular"
        ),
        sa.Column("status", sa.String(length=30), server_default="scheduled"),
        sa.Column("agenda", sa.Text(), nullable=True),
        sa.Column("discussion_notes", sa.Text(), nullable=True),
        sa.Column("decisions", sa.JSON(), nullable=True),
        sa.Column("action_items", sa.JSON(), nullable=True),
        sa.Column("duration_minutes", sa.Integer(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attendees", sa.JSON(), nullable=True),
        sa.Column("invited_user_ids", sa.JSON(), nullable=True),
        sa.Column("is_recorded", sa.Boolean(), server_default=sa.text("false")),
        sa.Column("recording_url", sa.String(length=500), nullable=True),
        sa.Column("follow_up_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("follow_up_notes", sa.Text(), nullable=True),
        sa.Column(
            "created_by",
            sa.Integer(),
            sa.ForeignKey("users.id"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
    )

    # ── MDT notes ───────────────────────────────────────────────────────
    op.create_table(
        "mdt_notes",
        sa.Column("id", sa.Integer(), primary_key=True, index=True),
        sa.Column(
            "team_id",
            sa.Integer(),
            sa.ForeignKey("mdt_teams.id", ondelete="SET NULL"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "meeting_id",
            sa.Integer(),
            sa.ForeignKey("mdt_meetings.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
        sa.Column(
            "author_id",
            sa.Integer(),
            sa.ForeignKey("users.id"),
            nullable=False,
            index=True,
        ),
        sa.Column("author_role", sa.String(length=100), nullable=True),
        sa.Column("note_type", sa.String(length=50), server_default="general"),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("is_urgent", sa.Boolean(), server_default=sa.text("false")),
        sa.Column(
            "requires_response", sa.Boolean(), server_default=sa.text("false")
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
    )

    # ── MDT chat messages ───────────────────────────────────────────────
    op.create_table(
        "mdt_chat_messages",
        sa.Column("id", sa.Integer(), primary_key=True, index=True),
        sa.Column(
            "team_id",
            sa.Integer(),
            sa.ForeignKey("mdt_teams.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "sender_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "message_type",
            sa.String(length=30),
            nullable=False,
            server_default="text",
        ),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "reply_to_message_id",
            sa.Integer(),
            sa.ForeignKey(
                "mdt_chat_messages.id", ondelete="SET NULL", use_alter=True
            ),
            nullable=True,
            index=True,
        ),
        sa.Column(
            "is_deleted",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
            index=True,
        ),
    )

    # ── MDT chat message reads ──────────────────────────────────────────
    op.create_table(
        "mdt_chat_message_reads",
        sa.Column("id", sa.Integer(), primary_key=True, index=True),
        sa.Column(
            "message_id",
            sa.Integer(),
            sa.ForeignKey("mdt_chat_messages.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "read_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "message_id", "user_id", name="uq_mdt_chat_message_read"
        ),
    )

    # ── Teleconsult sessions ────────────────────────────────────────────
    op.create_table(
        "teleconsult_sessions",
        sa.Column("id", sa.Integer(), primary_key=True, index=True),
        sa.Column(
            "doctor_id",
            sa.Integer(),
            sa.ForeignKey("users.id"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "patient_id",
            sa.Integer(),
            sa.ForeignKey("patients.id"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "session_code", sa.String(length=20), unique=True, nullable=False
        ),
        sa.Column("title", sa.String(length=200), nullable=True),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "duration_minutes", sa.Integer(), server_default=sa.text("30")
        ),
        sa.Column("timezone", sa.String(length=50), server_default="UTC"),
        sa.Column("status", sa.String(length=20), server_default="scheduled"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("actual_duration_minutes", sa.Integer(), nullable=True),
        sa.Column("platform", sa.String(length=50), nullable=True),
        sa.Column("room_url", sa.String(length=500), nullable=True),
        sa.Column("is_recorded", sa.Boolean(), server_default=sa.text("false")),
        sa.Column("recording_url", sa.String(length=500), nullable=True),
        sa.Column(
            "recording_consent",
            sa.Boolean(),
            server_default=sa.text("false"),
        ),
        sa.Column("doctor_notes", sa.Text(), nullable=True),
        sa.Column("patient_feedback", sa.Text(), nullable=True),
        sa.Column("patient_rating", sa.Integer(), nullable=True),
        sa.Column(
            "plan_modified", sa.Boolean(), server_default=sa.text("false")
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
    )

    # ── Teleconsult reminders ───────────────────────────────────────────
    op.create_table(
        "teleconsult_reminders",
        sa.Column("id", sa.Integer(), primary_key=True, index=True),
        sa.Column(
            "session_id",
            sa.Integer(),
            sa.ForeignKey("teleconsult_sessions.id"),
            nullable=False,
            index=True,
        ),
        sa.Column("recipient_type", sa.String(length=20), nullable=False),
        sa.Column("recipient_id", sa.Integer(), nullable=False),
        sa.Column(
            "remind_before_minutes", sa.Integer(), server_default=sa.text("30")
        ),
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent", sa.Boolean(), server_default=sa.text("false")),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_via", sa.String(length=20), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
    )

    # ── Teleconsult availability ────────────────────────────────────────
    op.create_table(
        "teleconsult_availability",
        sa.Column("id", sa.Integer(), primary_key=True, index=True),
        sa.Column(
            "doctor_id",
            sa.Integer(),
            sa.ForeignKey("users.id"),
            nullable=False,
            index=True,
        ),
        sa.Column("day_of_week", sa.Integer(), nullable=False),
        sa.Column("start_time", sa.String(length=5), nullable=False),
        sa.Column("end_time", sa.String(length=5), nullable=False),
        sa.Column(
            "slot_duration_minutes",
            sa.Integer(),
            server_default=sa.text("30"),
        ),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
    )


def downgrade() -> None:
    for tbl in (
        "teleconsult_availability",
        "teleconsult_reminders",
        "teleconsult_sessions",
        "mdt_chat_message_reads",
        "mdt_chat_messages",
        "mdt_notes",
        "mdt_meetings",
        "mdt_members",
        "mdt_teams",
    ):
        op.drop_table(tbl)
