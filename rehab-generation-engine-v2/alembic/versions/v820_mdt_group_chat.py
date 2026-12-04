"""v820: MDT group chat tables

Revision ID: v820_mdt_group_chat
Revises: v819_evidence_ledger_violations
Create Date: 2026-03-28 23:40:00

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


# revision identifiers, used by Alembic.
revision = "v820_mdt_group_chat"
down_revision = "v819_evidence_ledger_violations"
branch_labels = None
depends_on = None


def _table_exists(table_name: str) -> bool:
    return inspect(op.get_bind()).has_table(table_name)


def upgrade() -> None:
    """Create MDT group chat tables."""
    if not _table_exists("mdt_chat_messages"):
        op.create_table(
            "mdt_chat_messages",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("team_id", sa.Integer(), nullable=False),
            sa.Column("sender_id", sa.Integer(), nullable=False),
            sa.Column("message_type", sa.String(length=30), nullable=False, server_default="text"),
            sa.Column("content", sa.Text(), nullable=False),
            sa.Column("reply_to_message_id", sa.Integer(), nullable=True),
            sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.ForeignKeyConstraint(["team_id"], ["mdt_teams.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["sender_id"], ["users.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["reply_to_message_id"], ["mdt_chat_messages.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_mdt_chat_messages_team_id", "mdt_chat_messages", ["team_id"])
        op.create_index("ix_mdt_chat_messages_sender_id", "mdt_chat_messages", ["sender_id"])
        op.create_index("ix_mdt_chat_messages_reply_to_message_id", "mdt_chat_messages", ["reply_to_message_id"])
        op.create_index("ix_mdt_chat_messages_created_at", "mdt_chat_messages", ["created_at"])

    if not _table_exists("mdt_chat_message_reads"):
        op.create_table(
            "mdt_chat_message_reads",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("message_id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("read_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.ForeignKeyConstraint(["message_id"], ["mdt_chat_messages.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("message_id", "user_id", name="uq_mdt_chat_message_read"),
        )
        op.create_index("ix_mdt_chat_message_reads_message_id", "mdt_chat_message_reads", ["message_id"])
        op.create_index("ix_mdt_chat_message_reads_user_id", "mdt_chat_message_reads", ["user_id"])


def downgrade() -> None:
    """Drop MDT group chat tables."""
    if _table_exists("mdt_chat_message_reads"):
        op.drop_index("ix_mdt_chat_message_reads_user_id", table_name="mdt_chat_message_reads")
        op.drop_index("ix_mdt_chat_message_reads_message_id", table_name="mdt_chat_message_reads")
        op.drop_table("mdt_chat_message_reads")

    if _table_exists("mdt_chat_messages"):
        op.drop_index("ix_mdt_chat_messages_created_at", table_name="mdt_chat_messages")
        op.drop_index("ix_mdt_chat_messages_reply_to_message_id", table_name="mdt_chat_messages")
        op.drop_index("ix_mdt_chat_messages_sender_id", table_name="mdt_chat_messages")
        op.drop_index("ix_mdt_chat_messages_team_id", table_name="mdt_chat_messages")
        op.drop_table("mdt_chat_messages")
