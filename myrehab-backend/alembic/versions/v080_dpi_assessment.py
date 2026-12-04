"""
v0.8.0 - Add DPI Assessment Table
=================================
Disability Prevention Index scoring system.

Revision ID: v080_dpi_assessment
Revises: v070_complete_features
Create Date: 2026-01-20
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSON

revision = 'v080_dpi_assessment'
down_revision = 'v070_complete_features'
branch_labels = None
depends_on = None


def table_exists(table_name):
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return table_name in inspector.get_table_names()


def upgrade():
    print("\n" + "="*50)
    print("v0.8.0 UPGRADE - DPI Assessment")
    print("="*50)
    
    if not table_exists('dpi_assessments'):
        op.create_table('dpi_assessments',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id', ondelete='CASCADE'), nullable=False, index=True),
            sa.Column('assessed_by', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
            sa.Column('dpi_score', sa.Integer(), nullable=False),
            sa.Column('risk_level', sa.String(20), nullable=False),
            sa.Column('risk_factors', JSON, nullable=True),
            sa.Column('age_risk_score', sa.Integer(), default=0),
            sa.Column('mobility_risk_score', sa.Integer(), default=0),
            sa.Column('comorbidity_risk_score', sa.Integer(), default=0),
            sa.Column('fall_risk_score', sa.Integer(), default=0),
            sa.Column('cognitive_risk_score', sa.Integer(), default=0),
            sa.Column('social_risk_score', sa.Integer(), default=0),
            sa.Column('adherence_risk_score', sa.Integer(), default=0),
            sa.Column('age', sa.Integer(), nullable=True),
            sa.Column('has_falls_history', sa.Boolean(), default=False),
            sa.Column('falls_count_last_year', sa.Integer(), default=0),
            sa.Column('lives_alone', sa.Boolean(), default=False),
            sa.Column('has_cognitive_decline', sa.Boolean(), default=False),
            sa.Column('comorbidity_count', sa.Integer(), default=0),
            sa.Column('mobility_level', sa.String(50), nullable=True),
            sa.Column('adherence_rate', sa.Float(), nullable=True),
            sa.Column('trend', sa.String(20), default='stable'),
            sa.Column('previous_score', sa.Integer(), nullable=True),
            sa.Column('clinical_notes', sa.Text(), nullable=True),
            sa.Column('recommended_interventions', JSON, nullable=True),
            sa.Column('assessment_date', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        print("  [+] Created dpi_assessments table")
    else:
        print("  [=] dpi_assessments already exists")
    
    print("\n    v0.8.0 DPI Assessment migration completed")


def downgrade():
    op.drop_table('dpi_assessments')
