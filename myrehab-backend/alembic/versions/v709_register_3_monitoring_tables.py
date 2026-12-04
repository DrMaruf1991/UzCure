"""Register 3 tables missing from Alembic migration history.

These tables were created by Base.metadata.create_all() at startup but never had
proper Alembic migrations. This migration registers them so Alembic can track
future schema changes (column additions, type changes, etc.).

Tables:
  - exercise_session_results: Patient exercise tracking (reps, sets, form scores)
  - patient_lab_results: Lab values for safety decisions (eGFR, K+, HbA1c)
  - patient_vital_signs: BP/HR/SpO2/weight for exercise safety thresholds

Evidence for clinical importance:
  - exercise_session_results: ACSM Guidelines 11th Ed (exercise monitoring)
  - patient_lab_results: KDIGO CKD 2024, ADA Standards 2024, ESC HF 2023
  - patient_vital_signs: AHA/ACC Guidelines, ACSM Exercise Testing 11th Ed

Revision ID: v709_monitoring_tables
Revises: v707_db_consolidation
Create Date: 2026-03-06
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers
revision = 'v709_monitoring_tables'
down_revision = 'v707_db_consolidation'
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing = set(inspector.get_table_names())

    # ================================================================
    # Table 1: exercise_session_results
    # HIGH-13: Exercise monitoring session results
    # ================================================================
    if 'exercise_session_results' not in existing:
        op.create_table(
            'exercise_session_results',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
            sa.Column('exercise_type', sa.String(100), nullable=False),
            sa.Column('reps_completed', sa.Integer(), server_default='0'),
            sa.Column('sets_completed', sa.Integer(), server_default='0'),
            sa.Column('hold_time_seconds', sa.Float(), server_default='0'),
            sa.Column('avg_form_score', sa.Float(), server_default='0'),
            sa.Column('max_rom_achieved', sa.Float(), server_default='0'),
            sa.Column('form_errors', sa.Text(), nullable=True),
            sa.Column('pain_reported', sa.Integer(), server_default='0'),
            sa.Column('session_duration_seconds', sa.Float(), server_default='0'),
            sa.Column('feedback_grade', sa.String(20), nullable=True),
            sa.Column('created_at', sa.DateTime(), server_default=sa.func.now()),
        )
        op.create_index('ix_esr_user_id', 'exercise_session_results', ['user_id'])
        op.create_index('ix_esr_exercise_type', 'exercise_session_results', ['exercise_type'])

    # ================================================================
    # Table 2: patient_lab_results
    # v6.2: Structured lab values for renal dose adjustment, drug safety
    # Evidence: KDIGO CKD 2024, ADA Diabetes Standards 2024
    # ================================================================
    if 'patient_lab_results' not in existing:
        op.create_table(
            'patient_lab_results',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id', ondelete='CASCADE'), nullable=False),
            sa.Column('test_name', sa.String(100), nullable=False),
            sa.Column('test_category', sa.String(50), nullable=True),
            sa.Column('loinc_code', sa.String(20), nullable=True),
            sa.Column('value', sa.Numeric(10, 3), nullable=False),
            sa.Column('unit', sa.String(30), nullable=False),
            sa.Column('reference_min', sa.Numeric(10, 3), nullable=True),
            sa.Column('reference_max', sa.Numeric(10, 3), nullable=True),
            sa.Column('is_abnormal', sa.Boolean(), server_default='false'),
            sa.Column('abnormal_direction', sa.String(10), nullable=True),
            sa.Column('collected_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('is_current', sa.Boolean(), server_default='true'),
            sa.Column('superseded_by', sa.Integer(), nullable=True),
            sa.Column('reported_by', sa.String(100), nullable=True),
            sa.Column('notes', sa.Text(), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('ix_plr_patient_id', 'patient_lab_results', ['patient_id'])
        op.create_index('ix_plr_test_name', 'patient_lab_results', ['test_name'])

    # ================================================================
    # Table 3: patient_vital_signs
    # v6.2: Vital signs for exercise safety thresholds
    # Evidence: AHA/ACC Guidelines, ACSM Exercise Testing 11th Ed
    # ================================================================
    if 'patient_vital_signs' not in existing:
        op.create_table(
            'patient_vital_signs',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id', ondelete='CASCADE'), nullable=False),
            sa.Column('recorded_by', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
            sa.Column('systolic_bp', sa.Integer(), nullable=True),
            sa.Column('diastolic_bp', sa.Integer(), nullable=True),
            sa.Column('heart_rate', sa.Integer(), nullable=True),
            sa.Column('respiratory_rate', sa.Integer(), nullable=True),
            sa.Column('temperature', sa.Numeric(4, 1), nullable=True),
            sa.Column('spo2', sa.Integer(), nullable=True),
            sa.Column('weight_kg', sa.Numeric(5, 1), nullable=True),
            sa.Column('height_cm', sa.Numeric(5, 1), nullable=True),
            sa.Column('bmi', sa.Numeric(4, 1), nullable=True),
            sa.Column('map_mmhg', sa.Integer(), nullable=True),
            sa.Column('position', sa.String(20), nullable=True),
            sa.Column('is_resting', sa.Boolean(), server_default='true'),
            sa.Column('notes', sa.Text(), nullable=True),
            sa.Column('recorded_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('ix_pvs_patient_id', 'patient_vital_signs', ['patient_id'])


def downgrade() -> None:
    op.drop_table('patient_vital_signs')
    op.drop_table('patient_lab_results')
    op.drop_table('exercise_session_results')
