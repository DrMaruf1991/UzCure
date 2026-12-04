"""Add flare classification fields v3.0

Revision ID: v090_flare_classification
Revises: v083_ai_consent
Create Date: 2026-01-23
"""
from alembic import op
import sqlalchemy as sa

revision = 'v090_flare_classification'
down_revision = 'v083_ai_consent'
branch_labels = None
depends_on = None


def upgrade():
    # Add flare classification columns to daily_logs
    op.add_column('daily_logs', sa.Column('pain_baseline', sa.Integer(), nullable=True))
    op.add_column('daily_logs', sa.Column('flare_type', sa.String(20), nullable=True))
    op.add_column('daily_logs', sa.Column('flare_reason', sa.String(200), nullable=True))
    op.add_column('daily_logs', sa.Column('auto_regression_triggered', sa.Boolean(), default=False))
    op.add_column('daily_logs', sa.Column('auto_regression_at', sa.DateTime(), nullable=True))
    
    # Add flare tracking to daily_log_history
    op.add_column('daily_log_history', sa.Column('warning_flares', sa.Integer(), default=0))
    op.add_column('daily_log_history', sa.Column('adverse_flares', sa.Integer(), default=0))


def downgrade():
    op.drop_column('daily_logs', 'pain_baseline')
    op.drop_column('daily_logs', 'flare_type')
    op.drop_column('daily_logs', 'flare_reason')
    op.drop_column('daily_logs', 'auto_regression_triggered')
    op.drop_column('daily_logs', 'auto_regression_at')
    op.drop_column('daily_log_history', 'warning_flares')
    op.drop_column('daily_log_history', 'adverse_flares')
