"""Separate registry media content review from asset availability."""
from alembic import op
import sqlalchemy as sa

revision = 'v1147_registry_media_content_review'
down_revision = 'v1146_generation_admission_bounds'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('exercise_library', sa.Column('video_content_sha256', sa.String(64), nullable=True))
    op.add_column('exercise_library', sa.Column('video_content_review', sa.JSON(), nullable=True))
    # No inferred approvals or bulk status changes: legacy rows have no recorded
    # content authority. Their URLs remain available for explicit Doctor preview.


def downgrade():
    op.drop_column('exercise_library', 'video_content_review')
    op.drop_column('exercise_library', 'video_content_sha256')
