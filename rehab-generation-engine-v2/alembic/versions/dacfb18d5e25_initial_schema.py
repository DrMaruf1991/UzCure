"""initial_schema

Revision ID: dacfb18d5e25
Revises:
Create Date: 2026-01-10 19:28:41.868647

Creates base tables: users, patients, doctors, rehab_plans
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'dacfb18d5e25'
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # USERS TABLE
    op.create_table('users',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('email', sa.String(255), unique=True, index=True, nullable=True),
        sa.Column('hashed_password', sa.String(255), nullable=True),
        sa.Column('role', sa.String(20), default='patient', index=True),
        sa.Column('is_active', sa.Boolean(), default=True),
        sa.Column('is_verified_doctor', sa.Boolean(), default=False),
        sa.Column('verified_at', sa.DateTime(), nullable=True),
        sa.Column('verified_by', sa.Integer(), nullable=True),
        sa.Column('phone', sa.String(20), unique=True, index=True, nullable=True),
        sa.Column('phone_verified', sa.Boolean(), default=False),
        sa.Column('phone_otp_hash', sa.String(255), nullable=True),
        sa.Column('phone_otp_expires_at', sa.DateTime(), nullable=True),
        sa.Column('phone_otp_attempts', sa.Integer(), default=0),
        sa.Column('refresh_token_hash', sa.String(255), nullable=True),
        sa.Column('refresh_token_jti', sa.String(255), nullable=True),
        sa.Column('refresh_token_expires_at', sa.String(50), nullable=True),
        sa.Column('full_name', sa.String(100), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now()),
    )

    # DOCTORS TABLE
    op.create_table('doctors',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), unique=True),
        sa.Column('specialty', sa.String(100), default='unspecified'),
    )

    # PATIENTS TABLE
    op.create_table('patients',
        sa.Column('id', sa.Integer(), primary_key=True, index=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('doctor_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('diagnosis', sa.String(), nullable=True),
        sa.Column('name', sa.String(), nullable=True),
        sa.Column('phone', sa.String(), nullable=True),
        sa.Column('is_pilot', sa.Boolean(), default=False),
        sa.Column('pilot_id', sa.String(100), nullable=True),
        sa.Column('cohort', sa.String(50), nullable=True),
        sa.Column('data_collection_strictness', sa.String(20), default='standard'),
        sa.Column('study_consent_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('study_withdrawn_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('region_type', sa.String(20), nullable=True),
        sa.Column('region_code', sa.String(50), nullable=True),
        sa.Column('connectivity_type', sa.String(20), nullable=True),
        sa.Column('literacy_level', sa.String(20), nullable=True),
        sa.Column('primary_language', sa.String(10), default='uz'),
        sa.Column('has_caregiver', sa.Boolean(), default=False),
        sa.Column('caregiver_name', sa.String(100), nullable=True),
        sa.Column('caregiver_phone', sa.String(20), nullable=True),
        sa.Column('caregiver_relationship', sa.String(50), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    # REHAB_PLANS TABLE
    op.create_table('rehab_plans',
        sa.Column('id', sa.Integer(), primary_key=True, index=True),
        sa.Column('version_number', sa.Float(), default=1.0, nullable=False),
        sa.Column('parent_plan_id', sa.Integer(), sa.ForeignKey('rehab_plans.id'), nullable=True),
        sa.Column('is_current_version', sa.Boolean(), default=True, index=True),
        sa.Column('is_approved', sa.Boolean(), default=False, index=True),
        sa.Column('approved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('approved_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('approval_checklist', sa.JSON(), nullable=True),
        sa.Column('protocol_template_id', sa.String(100), nullable=True),
        sa.Column('protocol_version', sa.String(20), nullable=True),
        sa.Column('protocol_status', sa.String(20), default='draft'),
        sa.Column('governance_approved_by', sa.String(200), nullable=True),
        sa.Column('governance_approval_date', sa.DateTime(timezone=True), nullable=True),
        sa.Column('governance_review_due', sa.DateTime(timezone=True), nullable=True),
        sa.Column('governance_safety_alerts', sa.JSON(), nullable=True),
        sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('doctor_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True, index=True),
        sa.Column('diagnosis', sa.String(500), nullable=False),
        sa.Column('diagnosis_icd_code', sa.String(20), nullable=True),
        sa.Column('diagnosis_stage', sa.String(100), nullable=True),
        sa.Column('plan_text', sa.Text(), nullable=True),
        sa.Column('duration_weeks', sa.Integer(), nullable=True),
        sa.Column('duration_days', sa.Integer(), nullable=True),
        sa.Column('duration_rationale', sa.Text(), nullable=True),
        sa.Column('total_phases', sa.Integer(), default=3),
        sa.Column('current_phase_number', sa.Integer(), default=1),
        sa.Column('status', sa.String(30), default='draft', index=True),
        sa.Column('baseline_mobility', sa.String(200), nullable=True),
        sa.Column('baseline_pain_score', sa.Integer(), nullable=True),
        sa.Column('baseline_adl_score', sa.String(100), nullable=True),
        sa.Column('baseline_endurance', sa.String(200), nullable=True),
        sa.Column('fall_risk', sa.Boolean(), default=False),
        sa.Column('osteoporosis_risk', sa.Boolean(), default=False),
        sa.Column('frailty_risk', sa.Boolean(), default=False),
        sa.Column('bleeding_risk', sa.Boolean(), default=False),
        sa.Column('weight_bearing_status', sa.String(100), nullable=True),
        sa.Column('rom_restrictions', sa.Text(), nullable=True),
        sa.Column('activity_precautions', sa.Text(), nullable=True),
        sa.Column('red_flags', sa.JSON(), nullable=True),
        sa.Column('stop_criteria', sa.JSON(), nullable=True),
        sa.Column('emergency_protocol', sa.Text(), nullable=True),
        sa.Column('clinical_interpretation', sa.JSON(), nullable=True),
        sa.Column('evidence_sources', sa.Text(), nullable=True),
        sa.Column('guideline_references', sa.JSON(), nullable=True),
        sa.Column('ai_provider', sa.String(50), nullable=True),
        sa.Column('ai_confidence_level', sa.String(50), nullable=True),
        sa.Column('ai_raw_response', sa.JSON(), nullable=True),
        sa.Column('short_term_goals', sa.Text(), nullable=True),
        sa.Column('long_term_goals', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('activated_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_table('rehab_plans')
    op.drop_table('patients')
    op.drop_table('doctors')
    op.drop_table('users')
