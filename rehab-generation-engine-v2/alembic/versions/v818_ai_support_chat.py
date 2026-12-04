"""v818: AI Support Chat Tables

Revision ID: v818_ai_support_chat
Revises: v817_plan_exercises_guard
Create Date: 2026-03-26 14:41:00

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = 'v818_ai_support_chat'
down_revision = 'v817_plan_ex_guard'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add support chat tables for AI-powered user assistance."""
    
    # support_conversations table
    op.create_table(
        'support_conversations',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('clinic_id', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(20), nullable=False, server_default='active'),
        sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['clinic_id'], ['clinics.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.CheckConstraint("status IN ('active', 'resolved', 'archived')", name='support_conversations_status_check')
    )
    op.create_index('ix_support_conversations_user_id', 'support_conversations', ['user_id'])
    op.create_index('ix_support_conversations_status', 'support_conversations', ['status'])
    op.create_index('ix_support_conversations_clinic_id', 'support_conversations', ['clinic_id'])
    
    # support_messages table
    op.create_table(
        'support_messages',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('conversation_id', sa.Integer(), nullable=False),
        sa.Column('sender_role', sa.String(20), nullable=False),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.ForeignKeyConstraint(['conversation_id'], ['support_conversations.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.CheckConstraint("sender_role IN ('user', 'ai')", name='support_messages_sender_check')
    )
    op.create_index('ix_support_messages_conversation_id', 'support_messages', ['conversation_id'])
    op.create_index('ix_support_messages_created_at', 'support_messages', ['created_at'])


def downgrade() -> None:
    """Remove support chat tables."""
    op.drop_index('ix_support_messages_created_at', table_name='support_messages')
    op.drop_index('ix_support_messages_conversation_id', table_name='support_messages')
    op.drop_table('support_messages')
    
    op.drop_index('ix_support_conversations_clinic_id', table_name='support_conversations')
    op.drop_index('ix_support_conversations_status', table_name='support_conversations')
    op.drop_index('ix_support_conversations_user_id', table_name='support_conversations')
    op.drop_table('support_conversations')
