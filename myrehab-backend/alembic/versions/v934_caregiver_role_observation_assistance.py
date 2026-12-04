"""add caregiver role observation and assistance tracking

Revision ID: v934_caregiver_obs_assist
Revises: v933_cme_events_multilingual
Create Date: 2026-04-30
"""
from alembic import op
import sqlalchemy as sa

revision = 'v934_caregiver_obs_assist'
down_revision = 'v933_cme_events_multilingual'
branch_labels = None
depends_on = None


def upgrade():
    # -------------------------------------------------------------------------
    # 1. caregiver_links — new permission flags
    # -------------------------------------------------------------------------
    op.add_column(
        'caregiver_links',
        sa.Column('can_log_exercises', sa.Boolean(), nullable=False, server_default=sa.text('true')),
    )
    op.add_column(
        'caregiver_links',
        sa.Column('can_view_observations', sa.Boolean(), nullable=False, server_default=sa.text('true')),
    )

    # -------------------------------------------------------------------------
    # 2. daily_tasks — caregiver assistance tracking columns
    # -------------------------------------------------------------------------
    op.add_column(
        'daily_tasks',
        sa.Column('logged_by_user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
    )
    op.add_column(
        'daily_tasks',
        sa.Column('assistance_level', sa.String(20), nullable=True),
    )
    op.add_column(
        'daily_tasks',
        sa.Column(
            'assisted_by_caregiver_link_id',
            sa.Integer(),
            sa.ForeignKey('caregiver_links.id'),
            nullable=True,
        ),
    )
    op.add_column(
        'daily_tasks',
        sa.Column('assistance_notes', sa.Text(), nullable=True),
    )
    op.add_column(
        'daily_tasks',
        sa.Column('caregiver_logged_at', sa.DateTime(timezone=True), nullable=True),
    )

    # -------------------------------------------------------------------------
    # 3. caregiver_observations — new table
    # -------------------------------------------------------------------------
    op.create_table(
        'caregiver_observations',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column(
            'caregiver_link_id',
            sa.Integer(),
            sa.ForeignKey('caregiver_links.id'),
            nullable=False,
        ),
        sa.Column(
            'patient_id',
            sa.Integer(),
            sa.ForeignKey('patients.id'),
            nullable=False,
        ),
        sa.Column('observation_date', sa.Date(), nullable=False),
        sa.Column('observation_text', sa.Text(), nullable=False),
        sa.Column('visible_to_doctor', sa.Boolean(), nullable=False, server_default=sa.text('true')),
        sa.Column('visible_to_nurse', sa.Boolean(), nullable=False, server_default=sa.text('true')),
        sa.Column('visible_to_patient', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column(
            'created_at',
            sa.DateTime(timezone=True),
            server_default=sa.text('now()'),
        ),
        sa.Column(
            'updated_at',
            sa.DateTime(timezone=True),
            server_default=sa.text('now()'),
        ),
    )
    op.create_index('ix_caregiver_observations_id', 'caregiver_observations', ['id'])
    op.create_index(
        'ix_caregiver_observations_caregiver_link_id',
        'caregiver_observations',
        ['caregiver_link_id'],
    )
    op.create_index(
        'ix_caregiver_observations_patient_id',
        'caregiver_observations',
        ['patient_id'],
    )


def downgrade():
    # Drop caregiver_observations table
    op.drop_index('ix_caregiver_observations_patient_id', table_name='caregiver_observations')
    op.drop_index('ix_caregiver_observations_caregiver_link_id', table_name='caregiver_observations')
    op.drop_index('ix_caregiver_observations_id', table_name='caregiver_observations')
    op.drop_table('caregiver_observations')

    # Remove daily_tasks assistance columns
    op.drop_column('daily_tasks', 'caregiver_logged_at')
    op.drop_column('daily_tasks', 'assistance_notes')
    op.drop_column('daily_tasks', 'assisted_by_caregiver_link_id')
    op.drop_column('daily_tasks', 'assistance_level')
    op.drop_column('daily_tasks', 'logged_by_user_id')

    # Remove caregiver_links permission flags
    op.drop_column('caregiver_links', 'can_view_observations')
    op.drop_column('caregiver_links', 'can_log_exercises')
