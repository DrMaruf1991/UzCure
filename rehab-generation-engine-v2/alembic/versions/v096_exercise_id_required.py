"""make_exercise_id_required

Revision ID: v096_exercise_id_required
Revises: 
Create Date: 2026-01-30
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers
revision = 'v096_exercise_id_required'
down_revision = 'v095_orthopedic_conditions'
branch_labels = None
depends_on = None


def upgrade():
    # First, update any NULL exercise_ids with a placeholder or backfill
    op.execute("""
        UPDATE plan_exercises 
        SET exercise_id = 'LEGACY_' || id::text 
        WHERE exercise_id IS NULL
    """)
    
    # Then make the column NOT NULL
    op.alter_column('plan_exercises', 'exercise_id',
        existing_type=sa.String(100),
        nullable=False
    )


def downgrade():
    op.alter_column('plan_exercises', 'exercise_id',
        existing_type=sa.String(100),
        nullable=True
    )
