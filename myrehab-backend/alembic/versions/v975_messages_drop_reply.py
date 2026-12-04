"""v975_messages_drop_reply — drop reply column + retire legacy attachments.

Doctor↔patient messages no longer support reply or file attachments. Reply
was the only thread-related schema column on `messages`; attachments lived in
`content` (encoded "name|safe|size" blob), not in a dedicated column.

Steps:
  1. Soft-delete legacy file/image rows so the new app (with FILE/IMAGE
     removed from the Python enum) doesn't LookupError when reading them.
     Rows stay for audit; `is_deleted=True` hides them from chat queries.
  2. Drop `reply_to_message_id` FK + index + column.

`is_deleted` and `edited_at` columns remain — delete/edit still supported.

Downgrade re-adds the reply column nullable + index + FK. Legacy attachment
soft-delete is NOT reversed — those rows stay hidden.
"""
from alembic import op
import sqlalchemy as sa


revision = "v975_messages_drop_reply"
down_revision = "v974_messages_chat_parity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # SQLAlchemy SQLEnum stores enum *names* (uppercase) in VARCHAR(20), not the
    # `value` ('text'/'file'). Match upper- and lower-case to be safe across
    # environments seeded by different code paths.
    op.execute(
        "UPDATE messages SET is_deleted = true "
        "WHERE upper(message_type) IN ('FILE', 'IMAGE') AND is_deleted = false"
    )
    op.drop_constraint("fk_messages_reply_to_message_id", "messages", type_="foreignkey")
    op.drop_index("ix_messages_reply_to_message_id", table_name="messages")
    op.drop_column("messages", "reply_to_message_id")


def downgrade() -> None:
    op.add_column(
        "messages",
        sa.Column("reply_to_message_id", sa.Integer(), nullable=True),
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
