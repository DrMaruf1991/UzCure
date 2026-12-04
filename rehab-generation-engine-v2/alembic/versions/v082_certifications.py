"""
v0.8.2 - Add Certification Tracking Tables
==========================================
Professional certification management.

Revision ID: v082_certifications
Revises: v081_mdt_collaboration
Create Date: 2026-01-20
"""

from alembic import op
import sqlalchemy as sa

revision = 'v082_certifications'
down_revision = 'v081_mdt_collaboration'
branch_labels = None
depends_on = None


def table_exists(table_name):
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return table_name in inspector.get_table_names()


def upgrade():
    print("\n" + "="*50)
    print("v0.8.2 UPGRADE - Certifications")
    print("="*50)
    
    if not table_exists('certifications'):
        op.create_table('certifications',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True),
            sa.Column('certification_name', sa.String(200), nullable=False),
            sa.Column('certification_code', sa.String(50), nullable=True),
            sa.Column('issuing_body', sa.String(200), nullable=False),
            sa.Column('category', sa.String(100), nullable=True),
            sa.Column('specialty', sa.String(100), nullable=True),
            sa.Column('issue_date', sa.Date(), nullable=False),
            sa.Column('expiry_date', sa.Date(), nullable=True),
            sa.Column('status', sa.String(30), default='active'),
            sa.Column('certificate_number', sa.String(100), nullable=True),
            sa.Column('verification_url', sa.String(500), nullable=True),
            sa.Column('is_verified', sa.Boolean(), default=False),
            sa.Column('verified_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('verified_by', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
            sa.Column('document_url', sa.String(500), nullable=True),
            sa.Column('notes', sa.Text(), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now()),
        )
        print("  [+] Created certifications table")
    
    if not table_exists('certification_requirements'):
        op.create_table('certification_requirements',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('role', sa.String(50), nullable=False),
            sa.Column('specialty', sa.String(100), nullable=True),
            sa.Column('certification_name', sa.String(200), nullable=False),
            sa.Column('issuing_body', sa.String(200), nullable=True),
            sa.Column('is_mandatory', sa.Boolean(), default=True),
            sa.Column('description', sa.Text(), nullable=True),
            sa.Column('is_active', sa.Boolean(), default=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        print("  [+] Created certification_requirements table")
    
    print("\n    v0.8.2 Certifications migration completed")


def downgrade():
    op.drop_table('certification_requirements')
    op.drop_table('certifications')
