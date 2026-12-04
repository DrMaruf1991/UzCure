"""add_ai_consent_table

Revision ID: v083_ai_consent
Revises: v082_certifications
Create Date: 2026-01-21

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v083_ai_consent'
down_revision: Union[str, None] = 'v082_certifications'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'ai_consents',
        sa.Column('id', sa.Integer(), primary_key=True, index=True),
        sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('ai_plan_generation', sa.Boolean(), default=False, nullable=False),
        sa.Column('ai_exercise_recommendations', sa.Boolean(), default=False, nullable=False),
        sa.Column('ai_progress_analysis', sa.Boolean(), default=False, nullable=False),
        sa.Column('ai_feedback_processing', sa.Boolean(), default=False, nullable=False),
        sa.Column('data_for_research', sa.Boolean(), default=False, nullable=False),
        sa.Column('consent_version', sa.String(20), default='1.0', nullable=False),
        sa.Column('consent_text_hash', sa.String(64), nullable=True),
        sa.Column('ip_address', sa.String(45), nullable=True),
        sa.Column('user_agent', sa.String(500), nullable=True),
        sa.Column('consented_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('is_withdrawn', sa.Boolean(), default=False, nullable=False),
        sa.Column('withdrawn_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('withdrawal_reason', sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table('ai_consents')
