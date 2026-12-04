"""Add AI audit log table for FDA compliance

Revision ID: v091_ai_audit_log
Revises: v090_flare_classification
Create Date: 2026-01-24

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'v091_ai_audit_log'
down_revision = '8cbdd24047c9'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'ai_audit_logs',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('audit_id', sa.String(36), nullable=False),
        sa.Column('timestamp', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('action_type', sa.String(50), nullable=False),
        sa.Column('patient_id', sa.Integer(), nullable=True),
        sa.Column('doctor_id', sa.Integer(), nullable=True),
        sa.Column('user_id', sa.Integer(), nullable=True),
        sa.Column('input_hash', sa.String(64), nullable=True),
        sa.Column('input_summary', sa.Text(), nullable=True),
        sa.Column('input_data', sa.JSON(), nullable=True),
        sa.Column('output_hash', sa.String(64), nullable=True),
        sa.Column('output_summary', sa.Text(), nullable=True),
        sa.Column('output_data', sa.JSON(), nullable=True),
        sa.Column('model_name', sa.String(100), nullable=True),
        sa.Column('model_version', sa.String(50), nullable=True),
        sa.Column('engine_version', sa.String(20), nullable=True),
        sa.Column('tokens_used', sa.Integer(), nullable=True),
        sa.Column('latency_seconds', sa.Float(), nullable=True),
        sa.Column('cache_hit', sa.String(10), default='false'),
        sa.Column('safety_flags', sa.JSON(), nullable=True),
        sa.Column('requires_review', sa.String(10), default='false'),
        sa.Column('reviewed_by_id', sa.Integer(), nullable=True),
        sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('status', sa.String(20), default='completed'),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('client_ip', sa.String(45), nullable=True),
        sa.Column('user_agent', sa.String(500), nullable=True),
        sa.Column('session_id', sa.String(100), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.PrimaryKeyConstraint('id')
    )
    
    # Create indexes
    op.create_index('ix_ai_audit_logs_audit_id', 'ai_audit_logs', ['audit_id'], unique=True)
    op.create_index('ix_ai_audit_logs_timestamp', 'ai_audit_logs', ['timestamp'])
    op.create_index('ix_ai_audit_logs_action_type', 'ai_audit_logs', ['action_type'])
    op.create_index('ix_ai_audit_logs_patient_id', 'ai_audit_logs', ['patient_id'])
    op.create_index('ix_ai_audit_logs_status', 'ai_audit_logs', ['status'])
    op.create_index('ix_audit_patient_time', 'ai_audit_logs', ['patient_id', 'timestamp'])
    op.create_index('ix_audit_doctor_time', 'ai_audit_logs', ['doctor_id', 'timestamp'])
    op.create_index('ix_audit_action_time', 'ai_audit_logs', ['action_type', 'timestamp'])
    op.create_index('ix_audit_status_review', 'ai_audit_logs', ['status', 'requires_review'])


def downgrade() -> None:
    op.drop_index('ix_audit_status_review', table_name='ai_audit_logs')
    op.drop_index('ix_audit_action_time', table_name='ai_audit_logs')
    op.drop_index('ix_audit_doctor_time', table_name='ai_audit_logs')
    op.drop_index('ix_audit_patient_time', table_name='ai_audit_logs')
    op.drop_index('ix_ai_audit_logs_status', table_name='ai_audit_logs')
    op.drop_index('ix_ai_audit_logs_patient_id', table_name='ai_audit_logs')
    op.drop_index('ix_ai_audit_logs_action_type', table_name='ai_audit_logs')
    op.drop_index('ix_ai_audit_logs_timestamp', table_name='ai_audit_logs')
    op.drop_index('ix_ai_audit_logs_audit_id', table_name='ai_audit_logs')
    op.drop_table('ai_audit_logs')
