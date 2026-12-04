"""Add audit recommendation models v0.8.0 - clean

Revision ID: 50b760c6da07
Revises: v090_flare_classification
Create Date: 2026-01-23

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '50b760c6da07'
down_revision = 'v090_flare_classification'
branch_labels = None
depends_on = None


def _col_exists(table_name, column_name):
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if table_name not in inspector.get_table_names():
        return False
    return column_name in [c['name'] for c in inspector.get_columns(table_name)]


def upgrade() -> None:
    bind = op.get_bind()
    existing_tables = sa.inspect(bind).get_table_names()

    # === NEW TABLES ===

    # Pilot Studies
    if 'pilot_studies' not in existing_tables:
        op.create_table('pilot_studies',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('pilot_id', sa.String(100), nullable=False),
            sa.Column('name', sa.String(255), nullable=False),
            sa.Column('description', sa.Text(), nullable=True),
            sa.Column('study_type', sa.String(50), nullable=True),
            sa.Column('cohorts', sa.JSON(), nullable=True),
            sa.Column('target_enrollment', sa.Integer(), nullable=True),
            sa.Column('current_enrollment', sa.Integer(), default=0),
            sa.Column('start_date', sa.DateTime(timezone=True), nullable=True),
            sa.Column('end_date', sa.DateTime(timezone=True), nullable=True),
            sa.Column('status', sa.String(30), default='planning'),
            sa.Column('principal_investigator', sa.String(200), nullable=True),
            sa.Column('ethics_approval_id', sa.String(100), nullable=True),
            sa.Column('ethics_approval_date', sa.DateTime(timezone=True), nullable=True),
            sa.Column('sponsor', sa.String(200), nullable=True),
            sa.Column('protocol_ids', sa.JSON(), nullable=True),
            sa.Column('inclusion_criteria', sa.JSON(), nullable=True),
            sa.Column('exclusion_criteria', sa.JSON(), nullable=True),
            sa.Column('primary_outcomes', sa.JSON(), nullable=True),
            sa.Column('secondary_outcomes', sa.JSON(), nullable=True),
            sa.Column('data_collection_strictness', sa.String(20), default='high'),
            sa.Column('required_assessments', sa.JSON(), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.PrimaryKeyConstraint('id')
        )
        op.create_index('ix_pilot_studies_pilot_id', 'pilot_studies', ['pilot_id'], unique=True)
        op.create_index('ix_pilot_studies_status', 'pilot_studies', ['status'])

    # Adverse Events
    if 'adverse_events' not in existing_tables:
        op.create_table('adverse_events',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('event_code', sa.String(50), nullable=False),
            sa.Column('patient_id', sa.Integer(), nullable=True),
            sa.Column('plan_id', sa.Integer(), nullable=True),
            sa.Column('exercise_id', sa.Integer(), nullable=True),
            sa.Column('protocol_template_id', sa.String(100), nullable=True),
            sa.Column('task_id', sa.Integer(), nullable=True),
            sa.Column('event_type', sa.String(50), nullable=False),
            sa.Column('severity', sa.String(20), nullable=False),
            sa.Column('description', sa.Text(), nullable=True),
            sa.Column('symptoms', sa.JSON(), nullable=True),
            sa.Column('onset_date', sa.DateTime(timezone=True), nullable=True),
            sa.Column('resolution_date', sa.DateTime(timezone=True), nullable=True),
            sa.Column('outcome', sa.String(50), nullable=True),
            sa.Column('action_taken', sa.String(100), nullable=True),
            sa.Column('relatedness', sa.String(30), nullable=True),
            sa.Column('contributing_factors', sa.JSON(), nullable=True),
            sa.Column('reported_by_role', sa.String(30), nullable=True),
            sa.Column('reported_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('reviewed_by_id', sa.Integer(), nullable=True),
            sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('review_notes', sa.Text(), nullable=True),
            sa.Column('status', sa.String(30), default='reported'),
            sa.Column('is_reportable', sa.Boolean(), default=False),
            sa.Column('regulatory_reported', sa.Boolean(), default=False),
            sa.Column('regulatory_report_date', sa.DateTime(timezone=True), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.PrimaryKeyConstraint('id')
        )
        op.create_index('ix_adverse_events_event_code', 'adverse_events', ['event_code'], unique=True)
        op.create_index('ix_adverse_events_event_type', 'adverse_events', ['event_type'])
        op.create_index('ix_adverse_events_severity', 'adverse_events', ['severity'])
        op.create_index('ix_adverse_events_status', 'adverse_events', ['status'])

    # Equity Metrics
    if 'equity_metrics' not in existing_tables:
        op.create_table('equity_metrics',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('date', sa.Date(), nullable=False),
            sa.Column('period_type', sa.String(20), default='daily'),
            sa.Column('region_code', sa.String(50), nullable=True),
            sa.Column('region_type', sa.String(20), nullable=True),
            sa.Column('total_patients', sa.Integer(), default=0),
            sa.Column('active_patients', sa.Integer(), default=0),
            sa.Column('new_registrations', sa.Integer(), default=0),
            sa.Column('rural_patients', sa.Integer(), default=0),
            sa.Column('urban_patients', sa.Integer(), default=0),
            sa.Column('male_patients', sa.Integer(), default=0),
            sa.Column('female_patients', sa.Integer(), default=0),
            sa.Column('online_patients', sa.Integer(), default=0),
            sa.Column('offline_patients', sa.Integer(), default=0),
            sa.Column('uzbek_patients', sa.Integer(), default=0),
            sa.Column('russian_patients', sa.Integer(), default=0),
            sa.Column('age_18_30', sa.Integer(), default=0),
            sa.Column('age_31_50', sa.Integer(), default=0),
            sa.Column('age_51_65', sa.Integer(), default=0),
            sa.Column('age_65_plus', sa.Integer(), default=0),
            sa.Column('plan_completion_rate_rural', sa.Float(), nullable=True),
            sa.Column('plan_completion_rate_urban', sa.Float(), nullable=True),
            sa.Column('plan_completion_rate_male', sa.Float(), nullable=True),
            sa.Column('plan_completion_rate_female', sa.Float(), nullable=True),
            sa.Column('pain_reduction_rural', sa.Float(), nullable=True),
            sa.Column('pain_reduction_urban', sa.Float(), nullable=True),
            sa.Column('tug_improvement_rural', sa.Float(), nullable=True),
            sa.Column('tug_improvement_urban', sa.Float(), nullable=True),
            sa.Column('avg_time_to_first_session_rural', sa.Float(), nullable=True),
            sa.Column('avg_time_to_first_session_urban', sa.Float(), nullable=True),
            sa.Column('dropout_rate_rural', sa.Float(), nullable=True),
            sa.Column('dropout_rate_urban', sa.Float(), nullable=True),
            sa.Column('adverse_events_rural', sa.Integer(), default=0),
            sa.Column('adverse_events_urban', sa.Integer(), default=0),
            sa.Column('flare_rate_rural', sa.Float(), nullable=True),
            sa.Column('flare_rate_urban', sa.Float(), nullable=True),
            sa.Column('estimated_hospital_days_saved', sa.Integer(), default=0),
            sa.Column('estimated_specialist_consults_saved', sa.Integer(), default=0),
            sa.Column('cost_per_recovered_patient', sa.Float(), nullable=True),
            sa.Column('detailed_breakdown', sa.JSON(), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.PrimaryKeyConstraint('id')
        )
        op.create_index('ix_equity_metrics_date', 'equity_metrics', ['date'])
        op.create_index('ix_equity_metrics_region_code', 'equity_metrics', ['region_code'])
        op.create_index('ix_equity_metrics_region_type', 'equity_metrics', ['region_type'])

    # === ADD COLUMNS TO EXISTING TABLES ===

    # Exercise Videos - education fields
    if not _col_exists('exercise_videos', 'patient_rationale'):
        op.add_column('exercise_videos', sa.Column('patient_rationale', sa.JSON(), nullable=True))
    if not _col_exists('exercise_videos', 'sensation_guide'):
        op.add_column('exercise_videos', sa.Column('sensation_guide', sa.JSON(), nullable=True))
    if not _col_exists('exercise_videos', 'clinical_rationale'):
        op.add_column('exercise_videos', sa.Column('clinical_rationale', sa.Text(), nullable=True))
    if not _col_exists('exercise_videos', 'contraindications'):
        op.add_column('exercise_videos', sa.Column('contraindications', sa.JSON(), nullable=True))
    if not _col_exists('exercise_videos', 'precautions'):
        op.add_column('exercise_videos', sa.Column('precautions', sa.JSON(), nullable=True))
    if not _col_exists('exercise_videos', 'evidence_level'):
        op.add_column('exercise_videos', sa.Column('evidence_level', sa.String(20), nullable=True))
    if not _col_exists('exercise_videos', 'evidence_sources'):
        op.add_column('exercise_videos', sa.Column('evidence_sources', sa.JSON(), nullable=True))
    if not _col_exists('exercise_videos', 'phase_suitability'):
        op.add_column('exercise_videos', sa.Column('phase_suitability', sa.JSON(), nullable=True))
    if not _col_exists('exercise_videos', 'difficulty_level'):
        op.add_column('exercise_videos', sa.Column('difficulty_level', sa.String(20), nullable=True))
    if not _col_exists('exercise_videos', 'equipment_needed'):
        op.add_column('exercise_videos', sa.Column('equipment_needed', sa.JSON(), nullable=True))

    # Patients - study context and equity fields
    if not _col_exists('patients', 'is_pilot'):
        op.add_column('patients', sa.Column('is_pilot', sa.Boolean(), default=False))
    if not _col_exists('patients', 'pilot_id'):
        op.add_column('patients', sa.Column('pilot_id', sa.String(100), nullable=True))
    if not _col_exists('patients', 'cohort'):
        op.add_column('patients', sa.Column('cohort', sa.String(50), nullable=True))
    if not _col_exists('patients', 'data_collection_strictness'):
        op.add_column('patients', sa.Column('data_collection_strictness', sa.String(20), default='standard'))
    if not _col_exists('patients', 'study_consent_at'):
        op.add_column('patients', sa.Column('study_consent_at', sa.DateTime(timezone=True), nullable=True))
    if not _col_exists('patients', 'study_withdrawn_at'):
        op.add_column('patients', sa.Column('study_withdrawn_at', sa.DateTime(timezone=True), nullable=True))
    if not _col_exists('patients', 'region_type'):
        op.add_column('patients', sa.Column('region_type', sa.String(20), nullable=True))
    if not _col_exists('patients', 'region_code'):
        op.add_column('patients', sa.Column('region_code', sa.String(50), nullable=True))
    if not _col_exists('patients', 'connectivity_type'):
        op.add_column('patients', sa.Column('connectivity_type', sa.String(20), nullable=True))
    if not _col_exists('patients', 'literacy_level'):
        op.add_column('patients', sa.Column('literacy_level', sa.String(20), nullable=True))
    if not _col_exists('patients', 'primary_language'):
        op.add_column('patients', sa.Column('primary_language', sa.String(10), default='uz'))
    if not _col_exists('patients', 'has_caregiver'):
        op.add_column('patients', sa.Column('has_caregiver', sa.Boolean(), default=False))
    if not _col_exists('patients', 'caregiver_name'):
        op.add_column('patients', sa.Column('caregiver_name', sa.String(100), nullable=True))
    if not _col_exists('patients', 'caregiver_phone'):
        op.add_column('patients', sa.Column('caregiver_phone', sa.String(20), nullable=True))
    if not _col_exists('patients', 'caregiver_relationship'):
        op.add_column('patients', sa.Column('caregiver_relationship', sa.String(50), nullable=True))

    # Rehab Plans - governance fields
    if not _col_exists('rehab_plans', 'protocol_template_id'):
        op.add_column('rehab_plans', sa.Column('protocol_template_id', sa.String(100), nullable=True))
    if not _col_exists('rehab_plans', 'protocol_version'):
        op.add_column('rehab_plans', sa.Column('protocol_version', sa.String(20), nullable=True))
    if not _col_exists('rehab_plans', 'protocol_status'):
        op.add_column('rehab_plans', sa.Column('protocol_status', sa.String(20), default='draft'))
    if not _col_exists('rehab_plans', 'governance_approved_by'):
        op.add_column('rehab_plans', sa.Column('governance_approved_by', sa.String(200), nullable=True))
    if not _col_exists('rehab_plans', 'governance_approval_date'):
        op.add_column('rehab_plans', sa.Column('governance_approval_date', sa.DateTime(timezone=True), nullable=True))
    if not _col_exists('rehab_plans', 'governance_review_due'):
        op.add_column('rehab_plans', sa.Column('governance_review_due', sa.DateTime(timezone=True), nullable=True))
    if not _col_exists('rehab_plans', 'governance_safety_alerts'):
        op.add_column('rehab_plans', sa.Column('governance_safety_alerts', sa.JSON(), nullable=True))


def downgrade() -> None:
    # Drop new columns from rehab_plans
    op.drop_column('rehab_plans', 'governance_safety_alerts')
    op.drop_column('rehab_plans', 'governance_review_due')
    op.drop_column('rehab_plans', 'governance_approval_date')
    op.drop_column('rehab_plans', 'governance_approved_by')
    op.drop_column('rehab_plans', 'protocol_status')
    op.drop_column('rehab_plans', 'protocol_version')
    op.drop_column('rehab_plans', 'protocol_template_id')

    # Drop new columns from patients
    op.drop_column('patients', 'caregiver_relationship')
    op.drop_column('patients', 'caregiver_phone')
    op.drop_column('patients', 'caregiver_name')
    op.drop_column('patients', 'has_caregiver')
    op.drop_column('patients', 'primary_language')
    op.drop_column('patients', 'literacy_level')
    op.drop_column('patients', 'connectivity_type')
    op.drop_column('patients', 'region_code')
    op.drop_column('patients', 'region_type')
    op.drop_column('patients', 'study_withdrawn_at')
    op.drop_column('patients', 'study_consent_at')
    op.drop_column('patients', 'data_collection_strictness')
    op.drop_column('patients', 'cohort')
    op.drop_column('patients', 'pilot_id')
    op.drop_column('patients', 'is_pilot')

    # Drop new columns from exercise_videos
    op.drop_column('exercise_videos', 'equipment_needed')
    op.drop_column('exercise_videos', 'difficulty_level')
    op.drop_column('exercise_videos', 'phase_suitability')
    op.drop_column('exercise_videos', 'evidence_sources')
    op.drop_column('exercise_videos', 'evidence_level')
    op.drop_column('exercise_videos', 'precautions')
    op.drop_column('exercise_videos', 'contraindications')
    op.drop_column('exercise_videos', 'clinical_rationale')
    op.drop_column('exercise_videos', 'sensation_guide')
    op.drop_column('exercise_videos', 'patient_rationale')

    # Drop new tables
    op.drop_table('equity_metrics')
    op.drop_table('adverse_events')
    op.drop_table('pilot_studies')
