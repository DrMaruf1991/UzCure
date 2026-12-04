"""Add v0.5.0 tables: invites, messages, daily_logs, baseline, actions

Revision ID: v050_new_features
Revises: a41c78e6d0d3
Create Date: 2026-01-10
"""
from alembic import op
import sqlalchemy as sa

revision = 'v050_new_features'
down_revision = 'a41c78e6d0d3'
branch_labels = None
depends_on = None

def table_exists(table_name):
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return table_name in inspector.get_table_names()

def upgrade() -> None:
    # doctor_patient is referenced by messages below but created much later
    # in v101_missing_tables — create it early here so the FK works.
    if not table_exists('doctor_patient'):
        op.create_table('doctor_patient',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id'), nullable=False),
            sa.Column('doctor_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
            sa.Column('role', sa.String(50), server_default='specialist'),
            sa.Column('status', sa.String(20), server_default='active'),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )

    if not table_exists('invite_tokens'):
        op.create_table('invite_tokens',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('token', sa.String(64), unique=True, index=True, nullable=False),
            sa.Column('doctor_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
            sa.Column('patient_name', sa.String(255), nullable=False),
            sa.Column('patient_phone', sa.String(20)),
            sa.Column('patient_email', sa.String(255)),
            sa.Column('diagnosis_hint', sa.String(500)),
            sa.Column('created_at', sa.DateTime()),
            sa.Column('expires_at', sa.DateTime(), nullable=False),
            sa.Column('used_at', sa.DateTime()),
            sa.Column('status', sa.String(20)),
            sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id'))
        )
    
    if not table_exists('messages'):
        op.create_table('messages',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('doctor_patient_id', sa.Integer(), sa.ForeignKey('doctor_patient.id'), nullable=False),
            sa.Column('sender_role', sa.String(20), nullable=False),
            sa.Column('sender_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
            sa.Column('message_type', sa.String(20)),
            sa.Column('content', sa.Text(), nullable=False),
            sa.Column('created_at', sa.DateTime()),
            sa.Column('read_at', sa.DateTime()),
            sa.Column('trigger_type', sa.String(50)),
            sa.Column('trigger_id', sa.Integer())
        )
    
    if not table_exists('message_templates'):
        op.create_table('message_templates',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('doctor_id', sa.Integer(), sa.ForeignKey('users.id')),
            sa.Column('name', sa.String(100), nullable=False),
            sa.Column('category', sa.String(50), nullable=False),
            sa.Column('content_en', sa.Text(), nullable=False),
            sa.Column('content_ru', sa.Text()),
            sa.Column('content_uz', sa.Text()),
            sa.Column('use_count', sa.Integer(), default=0),
            sa.Column('is_active', sa.Boolean(), default=True),
            sa.Column('created_at', sa.DateTime())
        )
    
    if not table_exists('daily_logs'):
        op.create_table('daily_logs',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id'), nullable=False),
            sa.Column('log_date', sa.Date(), nullable=False),
            sa.Column('pain_score', sa.Integer()),
            sa.Column('pain_location', sa.String(100)),
            sa.Column('pain_notes', sa.Text()),
            sa.Column('fatigue_level', sa.String(20)),
            sa.Column('has_swelling', sa.Boolean()),
            sa.Column('swelling_location', sa.String(100)),
            sa.Column('felt_safe', sa.Boolean()),
            sa.Column('something_wrong', sa.Boolean(), default=False),
            sa.Column('something_wrong_description', sa.Text()),
            sa.Column('tasks_assigned', sa.Integer(), default=0),
            sa.Column('tasks_completed', sa.Integer(), default=0),
            sa.Column('mood_score', sa.Integer()),
            sa.Column('notes', sa.Text()),
            sa.Column('created_at', sa.DateTime()),
            sa.Column('updated_at', sa.DateTime()),
            sa.Column('alert_triggered', sa.Boolean(), default=False),
            sa.Column('alert_type', sa.String(50)),
            sa.Column('alert_acknowledged_at', sa.DateTime()),
            sa.Column('alert_acknowledged_by', sa.Integer(), sa.ForeignKey('users.id'))
        )
    
    if not table_exists('daily_log_history'):
        op.create_table('daily_log_history',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id'), nullable=False),
            sa.Column('period_type', sa.String(20), nullable=False),
            sa.Column('period_start', sa.Date(), nullable=False),
            sa.Column('period_end', sa.Date(), nullable=False),
            sa.Column('avg_pain_score', sa.Float()),
            sa.Column('max_pain_score', sa.Integer()),
            sa.Column('days_with_swelling', sa.Integer(), default=0),
            sa.Column('avg_completion_rate', sa.Float()),
            sa.Column('total_logs', sa.Integer(), default=0),
            sa.Column('alerts_triggered', sa.Integer(), default=0),
            sa.Column('created_at', sa.DateTime())
        )
    
    if not table_exists('baseline_assessments'):
        op.create_table('baseline_assessments',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id'), unique=True, nullable=False),
            sa.Column('doctor_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
            sa.Column('primary_diagnosis', sa.String(255), nullable=False),
            sa.Column('diagnosis_icd10', sa.String(20)),
            sa.Column('diagnosis_date', sa.DateTime()),
            sa.Column('diagnosis_details', sa.Text()),
            sa.Column('secondary_diagnoses', sa.JSON()),
            sa.Column('functional_level', sa.String(50), nullable=False),
            sa.Column('mobility_status', sa.String(100)),
            sa.Column('baseline_pain', sa.Integer()),
            sa.Column('baseline_function', sa.Integer()),
            sa.Column('red_flags', sa.JSON()),
            sa.Column('red_flags_notes', sa.Text()),
            sa.Column('absolute_contraindications', sa.Text()),
            sa.Column('relative_contraindications', sa.Text()),
            sa.Column('comorbidities', sa.JSON()),
            sa.Column('comorbidities_details', sa.Text()),
            sa.Column('medications', sa.JSON()),
            sa.Column('safety_thresholds', sa.JSON()),
            sa.Column('patient_goals', sa.Text()),
            sa.Column('clinical_goals', sa.Text()),
            sa.Column('expected_duration_weeks', sa.Integer()),
            sa.Column('expected_duration_months', sa.Integer()),
            sa.Column('is_complete', sa.Boolean(), default=False),
            sa.Column('completed_at', sa.DateTime()),
            sa.Column('created_at', sa.DateTime()),
            sa.Column('updated_at', sa.DateTime())
        )
    
    if not table_exists('doctor_actions'):
        op.create_table('doctor_actions',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id'), nullable=False),
            sa.Column('plan_id', sa.Integer(), sa.ForeignKey('rehab_plans.id')),
            sa.Column('doctor_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
            sa.Column('action_type', sa.String(50), nullable=False),
            sa.Column('rationale', sa.Text(), nullable=False),
            sa.Column('previous_state', sa.JSON()),
            sa.Column('new_state', sa.JSON()),
            sa.Column('changes_summary', sa.Text()),
            sa.Column('expected_resume_date', sa.DateTime()),
            sa.Column('pause_reason', sa.String(100)),
            sa.Column('escalation_to', sa.String(100)),
            sa.Column('escalation_urgency', sa.String(20)),
            sa.Column('patient_notified', sa.Boolean(), default=False),
            sa.Column('notification_sent_at', sa.DateTime()),
            sa.Column('outcome', sa.Text()),
            sa.Column('outcome_recorded_at', sa.DateTime()),
            sa.Column('triggered_by', sa.String(50)),
            sa.Column('created_at', sa.DateTime())
        )

def downgrade() -> None:
    op.drop_table('doctor_actions')
    op.drop_table('baseline_assessments')
    op.drop_table('daily_log_history')
    op.drop_table('daily_logs')
    op.drop_table('message_templates')
    op.drop_table('messages')
    op.drop_table('invite_tokens')
    # The upgrade creates doctor_patient too (when missing, which it always is on
    # a database built from this chain); left behind, its foreign key to patients
    # stopped the initial schema's downgrade (E5).
    op.execute("DROP TABLE IF EXISTS doctor_patient")
