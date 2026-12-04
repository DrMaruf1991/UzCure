"""v1134 — attachment columns on doctor↔patient messages.

v975 retired attachments that were packed into `content` as "name|safe|size".
They return as real columns. `message_type` is VARCHAR(20), never a native PG
enum (see v974), so the new IMAGE/FILE/VIDEO names need no type change. The
rows v975 soft-deleted become readable again and stay hidden (is_deleted).
"""
from alembic import op
import sqlalchemy as sa

revision = "v1134_messages_attachments"
down_revision = "v1133_plan_job_updated_at"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("messages", sa.Column("attachment_path", sa.String(255), nullable=True))
    op.add_column("messages", sa.Column("attachment_name", sa.String(255), nullable=True))
    op.add_column("messages", sa.Column("attachment_size", sa.Integer(), nullable=True))
    op.add_column("messages", sa.Column("attachment_mime", sa.String(100), nullable=True))


def downgrade() -> None:
    for column in ("attachment_mime", "attachment_size", "attachment_name", "attachment_path"):
        op.drop_column("messages", column)
