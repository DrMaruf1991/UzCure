"""Add nurse_visits table

Revision ID: v100_nurse_visits
Revises: v099_ortho_cardiac_conds
Create Date: 2025-01-31
"""
from alembic import op
import sqlalchemy as sa

revision = 'v100_nurse_visits'
down_revision = 'v099_ortho_cardiac_conds'
branch_labels = None
depends_on = None

def upgrade():
    op.create_table(
        'nurse_visits',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id'), nullable=False),
        sa.Column('patient_name', sa.String(255), nullable=False),
        sa.Column('patient_address', sa.Text(), nullable=False),
        sa.Column('latitude', sa.Float(), nullable=True),
        sa.Column('longitude', sa.Float(), nullable=True),
        sa.Column('visit_type', sa.String(50), nullable=False),
        sa.Column('scheduled_date', sa.Date(), nullable=False),
        sa.Column('scheduled_time', sa.String(10), nullable=False),
        sa.Column('status', sa.String(50), default='scheduled'),
        sa.Column('priority', sa.String(20), default='medium'),
        sa.Column('notes', sa.Text(), nullable=True),
        sa.Column('assigned_nurse', sa.String(255), nullable=False),
        sa.Column('outcome', sa.Text(), nullable=True),
        sa.Column('vitals', sa.JSON(), nullable=True),
        sa.Column('nurse_latitude', sa.Float(), nullable=True),
        sa.Column('nurse_longitude', sa.Float(), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.func.now()),
        sa.Column('completed_at', sa.DateTime(), nullable=True),
    )
    op.create_index('ix_nurse_visits_patient_id', 'nurse_visits', ['patient_id'])
    op.create_index('ix_nurse_visits_scheduled_date', 'nurse_visits', ['scheduled_date'])

def downgrade():
    op.drop_table('nurse_visits')
