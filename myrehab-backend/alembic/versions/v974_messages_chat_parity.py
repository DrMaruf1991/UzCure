"""v974_messages_chat_parity — add reply/edit/soft-delete columns to messages.

Brings doctor↔patient `messages` to feature-parity with MDT group chat
(`mdt_chat_messages`), which already supports threaded replies, in-place edits,
and soft deletes. Three new columns:

  * `reply_to_message_id INT NULL REFERENCES messages(id) ON DELETE SET NULL`
    — threaded reply target. SET NULL so deleting a quoted message keeps the
    reply but drops the dangling pointer (matches MDT precedent).
  * `is_deleted BOOLEAN NOT NULL DEFAULT false` — soft delete. Reads filter
    this out; the row is retained for audit/thread integrity.
  * `edited_at TIMESTAMP NULL` — set on in-place edit so the UI can flag it.

File attachments reuse the existing `content` field (encoded "name|safe|size")
plus `message_type` IN ('file','image'); `message_type` is already VARCHAR(20)
(never a native PG enum) so no type change is needed here.

No tenancy column added — `messages` scopes via `doctor_patient_id` →
`doctor_patient.clinic_id`, unchanged.
"""
from alembic import op
import sqlalchemy as sa


revision = "v974_messages_chat_parity"
down_revision = "v973_mdt_teams_clinic_id"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "messages",
        sa.Column("reply_to_message_id", sa.Integer(), nullable=True),
    )
    op.add_column(
        "messages",
        sa.Column(
            "is_deleted",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column(
        "messages",
        sa.Column("edited_at", sa.DateTime(), nullable=True),
    )
    op.create_index(
        "ix_messages_reply_to_message_id",
        "messages",
        ["reply_to_message_id"],
    )
    op.create_foreign_key(
        "fk_messages_reply_to_message_id",
        "messages",
        "messages",
        ["reply_to_message_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_messages_reply_to_message_id", "messages", type_="foreignkey")
    op.drop_index("ix_messages_reply_to_message_id", table_name="messages")
    op.drop_column("messages", "edited_at")
    op.drop_column("messages", "is_deleted")
    op.drop_column("messages", "reply_to_message_id")
