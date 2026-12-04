"""Add exercise_id to plan_exercise table

Revision ID: neuro_registry_001
Revises: 
Create Date: 2026-01-24

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers
revision = 'neuro_registry_001'
down_revision = 'v093_indexes_constraints'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_cols = [c['name'] for c in inspector.get_columns('plan_exercises')] if 'plan_exercises' in inspector.get_table_names() else []

    if 'exercise_id' not in existing_cols:
        op.add_column(
            'plan_exercises',
            sa.Column('exercise_id', sa.String(100), nullable=True, index=True)
        )
        op.execute("""
            COMMENT ON COLUMN plan_exercises.exercise_id IS
            'Canonical exercise ID from registry (e.g., NEURO_BRAIN_UL_REACH_SIT_001)'
        """)


def downgrade():
    op.drop_column('plan_exercises', 'exercise_id')
