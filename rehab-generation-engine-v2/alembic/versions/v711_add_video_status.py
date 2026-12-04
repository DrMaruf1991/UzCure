"""Add video_status column to exercise_library.

PIPE-06 FIX: Track whether video URLs are verified, placeholder, pending, or unavailable.
Before this fix, placeholder URLs (https://videos.myrehab.app/...) passed validation
because bool("placeholder_url") == True.

Revision ID: v711_add_video_status
Revises: v710_merge_final_head
Create Date: 2026-03-14
"""
from alembic import op
import sqlalchemy as sa

revision = 'v711_add_video_status'
down_revision = 'v710_merge_final_head'
branch_labels = None
depends_on = None


def upgrade():
    # Add video_status column with default 'placeholder'
    # All existing exercises with video_url get 'placeholder' (URLs not yet verified)
    # Exercises without video_url get 'unavailable'
    op.add_column('exercise_library',
        sa.Column('video_status', sa.String(20), nullable=True, server_default='placeholder')
    )
    # Set unavailable for exercises with no video_url
    op.execute(
        "UPDATE exercise_library SET video_status = 'unavailable' WHERE video_url IS NULL"
    )
    # Set placeholder for exercises with video_url (not yet verified)
    op.execute(
        "UPDATE exercise_library SET video_status = 'placeholder' WHERE video_url IS NOT NULL AND video_status IS NULL"
    )


def downgrade():
    op.drop_column('exercise_library', 'video_status')
