"""Add EquityMetrics, UniversalAssessment, PilotStudy tables

Revision ID: v092_missing_models
Revises: v091_ai_audit_log
Create Date: 2026-01-24

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = 'v092_missing_models'
down_revision = 'v091_ai_audit_log'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Check if tables already exist before creating
    from sqlalchemy import inspect
    from alembic import op
    
    conn = op.get_bind()
    inspector = inspect(conn)
    existing_tables = inspector.get_table_names()
    
    # Only create tables that don't exist
    # EquityMetrics table
    if 'equity_metrics' not in existing_tables:
        op.create_table('equity_metrics',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('patient_id', sa.Integer(), nullable=False),
        sa.Column('plan_id', sa.Integer(), nullable=True),
        
        # Demographic factors
        sa.Column('age_group', sa.String(50), nullable=True),
        sa.Column('gender', sa.String(20), nullable=True),
        sa.Column('ethnicity', sa.String(100), nullable=True),
        sa.Column('primary_language', sa.String(50), nullable=True),
        sa.Column('education_level', sa.String(50), nullable=True),
        sa.Column('income_bracket', sa.String(50), nullable=True),
        
        # Access factors
        sa.Column('has_internet_access', sa.Boolean(), default=True),
        sa.Column('has_smartphone', sa.Boolean(), default=True),
        sa.Column('distance_to_clinic_km', sa.Float(), nullable=True),
        sa.Column('transportation_access', sa.String(50), nullable=True),
        sa.Column('rural_urban', sa.String(20), nullable=True),
        
        # Health literacy
        sa.Column('health_literacy_score', sa.Integer(), nullable=True),
        sa.Column('tech_literacy_score', sa.Integer(), nullable=True),
        
        # Outcome tracking
        sa.Column('baseline_functional_score', sa.Float(), nullable=True),
        sa.Column('current_functional_score', sa.Float(), nullable=True),
        sa.Column('adherence_rate', sa.Float(), nullable=True),
        sa.Column('engagement_score', sa.Float(), nullable=True),
        
        # Timestamps
        sa.Column('assessed_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), onupdate=sa.func.now()),
        
        sa.PrimaryKeyConstraint('id'),
        sa.ForeignKeyConstraint(['patient_id'], ['patients.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['plan_id'], ['rehab_plans.id'], ondelete='SET NULL'),
    )
        op.create_index('ix_equity_metrics_patient_id', 'equity_metrics', ['patient_id'])

    # UniversalAssessment table (universal_scales)
    if 'universal_assessments' not in existing_tables:
        op.create_table('universal_assessments',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('patient_id', sa.Integer(), nullable=False),
            sa.Column('assessor_id', sa.Integer(), nullable=True),
            sa.Column('plan_id', sa.Integer(), nullable=True),

            # Assessment type
            sa.Column('scale_type', sa.String(50), nullable=False),  # berg, barthel, tug, vas, etc.
            sa.Column('scale_version', sa.String(20), nullable=True),

            # Scores
            sa.Column('total_score', sa.Float(), nullable=False),
            sa.Column('max_possible_score', sa.Float(), nullable=True),
            sa.Column('percentage_score', sa.Float(), nullable=True),
            sa.Column('interpretation', sa.String(100), nullable=True),  # normal, mild, moderate, severe

            # Detailed scores (JSON for flexibility)
            sa.Column('subscale_scores', sa.JSON(), nullable=True),
            sa.Column('item_responses', sa.JSON(), nullable=True),

            # Context
            sa.Column('assessment_context', sa.String(50), nullable=True),  # baseline, progress, discharge
            sa.Column('notes', sa.Text(), nullable=True),

            # Timestamps
            sa.Column('assessed_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),

            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['patient_id'], ['patients.id'], ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['assessor_id'], ['users.id'], ondelete='SET NULL'),
            sa.ForeignKeyConstraint(['plan_id'], ['rehab_plans.id'], ondelete='SET NULL'),
        )
        op.create_index('ix_universal_assessments_patient_id', 'universal_assessments', ['patient_id'])
        op.create_index('ix_universal_assessments_scale_type', 'universal_assessments', ['scale_type'])
    
    # PilotStudy table
    if 'pilot_studies' not in existing_tables:
        op.create_table('pilot_studies',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('study_name', sa.String(200), nullable=False),
            sa.Column('study_code', sa.String(50), nullable=False, unique=True),
            sa.Column('description', sa.Text(), nullable=True),

            # Study parameters
            sa.Column('target_enrollment', sa.Integer(), nullable=True),
            sa.Column('current_enrollment', sa.Integer(), default=0),
            sa.Column('inclusion_criteria', sa.JSON(), nullable=True),
            sa.Column('exclusion_criteria', sa.JSON(), nullable=True),

            # Status
            sa.Column('status', sa.String(20), default='planning'),  # planning, recruiting, active, completed, cancelled
            sa.Column('start_date', sa.Date(), nullable=True),
            sa.Column('end_date', sa.Date(), nullable=True),

            # Outcomes
            sa.Column('primary_outcome', sa.String(200), nullable=True),
            sa.Column('secondary_outcomes', sa.JSON(), nullable=True),

            # Lead researcher
            sa.Column('principal_investigator_id', sa.Integer(), nullable=True),
            sa.Column('institution', sa.String(200), nullable=True),

            # Timestamps
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), onupdate=sa.func.now()),

            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['principal_investigator_id'], ['users.id'], ondelete='SET NULL'),
        )
        op.create_index('ix_pilot_studies_study_code', 'pilot_studies', ['study_code'])
        op.create_index('ix_pilot_studies_status', 'pilot_studies', ['status'])

    # PilotStudyParticipant junction table
    if 'pilot_study_participants' not in existing_tables:
        op.create_table('pilot_study_participants',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('study_id', sa.Integer(), nullable=False),
            sa.Column('patient_id', sa.Integer(), nullable=False),
            sa.Column('enrolled_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('status', sa.String(20), default='enrolled'),  # enrolled, active, completed, withdrawn
            sa.Column('withdrawal_reason', sa.Text(), nullable=True),
            sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),

            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['study_id'], ['pilot_studies.id'], ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['patient_id'], ['patients.id'], ondelete='CASCADE'),
            sa.UniqueConstraint('study_id', 'patient_id', name='uq_study_patient'),
        )


def downgrade() -> None:
    # pilot_studies and equity_metrics come from 50b760c6da07 (a sibling branch)
    # on a database built from this chain; this revision only adds the other two.
    # Dropping all four stopped 50b760c6da07's downgrade and `alembic downgrade
    # base` (E5; measured on PostgreSQL 16, 2026-10-05).
    op.drop_table('pilot_study_participants')
    op.drop_table('universal_assessments')
