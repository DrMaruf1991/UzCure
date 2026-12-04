"""add regression_criteria to rehab_phase

Revision ID: 61daa70c4a08
Revises: v060_version_control_safety
Create Date: 2026-01-16

"""
from alembic import op
import sqlalchemy as sa

revision = '61daa70c4a08'
down_revision = 'v060_version_control_safety'
branch_labels = None
depends_on = None

def upgrade():
    op.add_column('rehab_phases', sa.Column('regression_criteria', sa.Text(), nullable=True))

def downgrade():
    op.drop_column('rehab_phases', 'regression_criteria')
