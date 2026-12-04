"""v821: Add edited_at to mdt_chat_messages
Revision ID: v821_mdt_chat_edit_and_typing
Revises: v820_mdt_group_chat
Create Date: 2026-03-30 11:30:00
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

# revision identifiers, used by Alembic.
revision = "v821_mdt_chat_edit_and_typing"
down_revision = "v820_mdt_group_chat"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)

    if "mdt_chat_messages" in inspector.get_table_names():
        columns = [c["name"] for c in inspector.get_columns("mdt_chat_messages")]
        if "edited_at" not in columns:
            op.add_column(
                "mdt_chat_messages",
                sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
            )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)

    if "mdt_chat_messages" in inspector.get_table_names():
        columns = [c["name"] for c in inspector.get_columns("mdt_chat_messages")]
        if "edited_at" in columns:
            op.drop_column("mdt_chat_messages", "edited_at")
