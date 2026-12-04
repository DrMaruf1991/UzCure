"""add doctor_clinical_cases and cme_events tables

Revision ID: v925
Revises: v924
Create Date: 2026-04-25
"""
from alembic import op
import sqlalchemy as sa

revision = 'v925'
down_revision = 'v924_add_password_setup_tokens'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'doctor_clinical_cases',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('case_type', sa.String(30), nullable=False),
        sa.Column('title', sa.String(200), nullable=False),
        sa.Column('specialty', sa.String(100), nullable=True),
        sa.Column('difficulty', sa.String(20), nullable=True),
        sa.Column('content', sa.JSON(), nullable=False),
        sa.Column('week_label', sa.String(20), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=True, server_default='1'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()')),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_doctor_clinical_cases_case_type', 'doctor_clinical_cases', ['case_type'])
    op.create_index('ix_doctor_clinical_cases_specialty', 'doctor_clinical_cases', ['specialty'])

    op.create_table(
        'doctor_clinical_case_completions',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('doctor_id', sa.Integer(), nullable=False),
        sa.Column('case_id', sa.Integer(), nullable=False),
        sa.Column('selected_answer', sa.String(10), nullable=True),
        sa.Column('is_correct', sa.Boolean(), nullable=True),
        sa.Column('completed_at', sa.DateTime(timezone=True), server_default=sa.text('now()')),
        sa.ForeignKeyConstraint(['doctor_id'], ['doctors.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['case_id'], ['doctor_clinical_cases.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_doctor_clinical_case_completions_doctor_id', 'doctor_clinical_case_completions', ['doctor_id'])

    op.create_table(
        'cme_events',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(300), nullable=False),
        sa.Column('organizer', sa.String(200), nullable=True),
        sa.Column('event_type', sa.String(30), nullable=False),
        sa.Column('start_date', sa.Date(), nullable=True),
        sa.Column('end_date', sa.Date(), nullable=True),
        sa.Column('location_city', sa.String(100), nullable=True),
        sa.Column('location_country', sa.String(100), nullable=True),
        sa.Column('is_virtual', sa.Boolean(), nullable=True, server_default='0'),
        sa.Column('cpd_credits', sa.Float(), nullable=True),
        sa.Column('registration_url', sa.String(500), nullable=True),
        sa.Column('abstract_deadline', sa.Date(), nullable=True),
        sa.Column('registration_deadline', sa.Date(), nullable=True),
        sa.Column('funding_amount', sa.String(100), nullable=True),
        sa.Column('eligibility_notes', sa.Text(), nullable=True),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('specialties', sa.JSON(), nullable=True),
        sa.Column('status', sa.String(20), nullable=True, server_default="'upcoming'"),
        sa.Column('is_active', sa.Boolean(), nullable=True, server_default='1'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()')),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_cme_events_event_type', 'cme_events', ['event_type'])


def downgrade():
    op.drop_table('doctor_clinical_case_completions')
    op.drop_table('doctor_clinical_cases')
    op.drop_index('ix_cme_events_event_type', table_name='cme_events')
    op.drop_table('cme_events')
