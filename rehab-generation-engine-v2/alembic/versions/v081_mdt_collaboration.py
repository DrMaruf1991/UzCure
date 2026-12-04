"""
v0.8.1 - Add MDT Collaboration Tables
=====================================
Multidisciplinary Team collaboration system.

Revision ID: v081_mdt_collaboration
Revises: v080_dpi_assessment
Create Date: 2026-01-20
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSON

revision = 'v081_mdt_collaboration'
down_revision = 'v080_dpi_assessment'
branch_labels = None
depends_on = None


def table_exists(table_name):
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return table_name in inspector.get_table_names()


def upgrade():
    print("\n" + "="*50)
    print("v0.8.1 UPGRADE - MDT Collaboration")
    print("="*50)
    
    # MDT Teams
    if not table_exists('mdt_teams'):
        op.create_table('mdt_teams',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id', ondelete='CASCADE'), nullable=False, index=True),
            sa.Column('team_name', sa.String(200), nullable=True),
            sa.Column('lead_doctor_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
            sa.Column('is_active', sa.Boolean(), default=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now()),
        )
        print("  [+] Created mdt_teams table")
    
    # MDT Members
    if not table_exists('mdt_members'):
        op.create_table('mdt_members',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('team_id', sa.Integer(), sa.ForeignKey('mdt_teams.id', ondelete='CASCADE'), nullable=False, index=True),
            sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
            sa.Column('name', sa.String(200), nullable=False),
            sa.Column('role', sa.String(100), nullable=False),
            sa.Column('specialty', sa.String(100), nullable=True),
            sa.Column('email', sa.String(255), nullable=True),
            sa.Column('phone', sa.String(50), nullable=True),
            sa.Column('is_external', sa.Boolean(), default=False),
            sa.Column('external_organization', sa.String(200), nullable=True),
            sa.Column('is_active', sa.Boolean(), default=True),
            sa.Column('joined_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        print("  [+] Created mdt_members table")
    
    # MDT Meetings
    if not table_exists('mdt_meetings'):
        op.create_table('mdt_meetings',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('team_id', sa.Integer(), sa.ForeignKey('mdt_teams.id', ondelete='CASCADE'), nullable=False, index=True),
            sa.Column('meeting_date', sa.DateTime(timezone=True), nullable=False),
            sa.Column('meeting_type', sa.String(50), default='regular'),
            sa.Column('status', sa.String(30), default='scheduled'),
            sa.Column('agenda', sa.Text(), nullable=True),
            sa.Column('discussion_notes', sa.Text(), nullable=True),
            sa.Column('decisions', JSON, nullable=True),
            sa.Column('action_items', JSON, nullable=True),
            sa.Column('attendees', JSON, nullable=True),
            sa.Column('follow_up_date', sa.DateTime(timezone=True), nullable=True),
            sa.Column('follow_up_notes', sa.Text(), nullable=True),
            sa.Column('created_by', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now()),
        )
        print("  [+] Created mdt_meetings table")
    
    # MDT Notes
    if not table_exists('mdt_notes'):
        op.create_table('mdt_notes',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('team_id', sa.Integer(), sa.ForeignKey('mdt_teams.id', ondelete='CASCADE'), nullable=False, index=True),
            sa.Column('meeting_id', sa.Integer(), sa.ForeignKey('mdt_meetings.id', ondelete='SET NULL'), nullable=True),
            sa.Column('author_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
            sa.Column('author_role', sa.String(100), nullable=True),
            sa.Column('note_type', sa.String(50), default='general'),
            sa.Column('content', sa.Text(), nullable=False),
            sa.Column('is_urgent', sa.Boolean(), default=False),
            sa.Column('requires_response', sa.Boolean(), default=False),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        print("  [+] Created mdt_notes table")
    
    print("\n    v0.8.1 MDT Collaboration migration completed")


def downgrade():
    op.drop_table('mdt_notes')
    op.drop_table('mdt_meetings')
    op.drop_table('mdt_members')
    op.drop_table('mdt_teams')
