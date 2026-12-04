"""Catch-up migration: Register 32 tables missing from migration history.

These tables were created by Base.metadata.create_all() in init_db.py but never
had proper Alembic migrations. This migration:
- Creates tables ONLY if they don't exist (idempotent for production)
- Enables Alembic --autogenerate to track future column changes
- Provides rollback path via downgrade()

Tables (32): clinics, condition_society_map, clinical_guidelines, evidence_cache,
  evidence_retraction_log, evidence_societies, exercise_cache, exercise_form_rules,
  exercise_library, feature_flags, llm_usage_logs, medication_rules,
  pharmacogenomic_rules, plan_generation_cache, safety_rules, sync_versions,
  user_sessions, alerts, caregiver_links, doctor_patient, patient_medications,
  outcome_assessments, plan_exercises, plan_visibility_rules, rehab_phases,
  progress_snapshots, teleconsult_sessions, teleconsult_availability, daily_tasks,
  caregiver_alerts, compliance_logs, teleconsult_reminders

Revision ID: v700_catchup_32_tables
Revises: v614_plan_gen_fixes
Create Date: 2026-02-21
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID, JSONB


# revision identifiers
revision = 'v700_catchup_32_tables'
down_revision = 'v614_plan_gen_fixes'
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing = set(inspector.get_table_names())

    # ================================================================
    # TIER 1: Independent tables (no FKs to tables in this migration)
    # ================================================================

    if 'clinics' not in existing:
        op.create_table(
            'clinics',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('name', sa.String(length=200), nullable=False),
            sa.Column('slug', sa.String(length=100), nullable=False, unique=True),
            sa.Column('address', sa.Text(), nullable=True),
            sa.Column('city', sa.String(length=100), nullable=True),
            sa.Column('country', sa.String(length=100), server_default=sa.text("'UZ'")),
            sa.Column('phone', sa.String(length=50), nullable=True),
            sa.Column('email', sa.String(length=200), nullable=True),
            sa.Column('license_number', sa.String(length=100), nullable=True),
            sa.Column('max_patients', sa.Integer(), server_default=sa.text('500')),
            sa.Column('max_doctors', sa.Integer(), server_default=sa.text('50')),
            sa.Column('is_active', sa.Boolean(), server_default=sa.text('true')),
            sa.Column('plan_tier', sa.String(length=50), server_default=sa.text("'standard'")),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('ix_clinics_slug', 'clinics', ['slug'], unique=True)

    if 'condition_society_map' not in existing:
        op.create_table(
            'condition_society_map',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('condition_code', sa.String(length=100), nullable=False),
            sa.Column('society_code', sa.String(length=50), nullable=False),
            sa.Column('is_primary', sa.Boolean(), server_default=sa.text('false')),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('ix_condition_society_map_condition_code', 'condition_society_map', ['condition_code'])
        op.create_index('ix_condition_society_map_society_code', 'condition_society_map', ['society_code'])

    if 'clinical_guidelines' not in existing:
        op.create_table(
            'clinical_guidelines',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('code', sa.String(length=100), nullable=False, unique=True),
            sa.Column('name', sa.String(length=300), nullable=False),
            sa.Column('organization', sa.String(length=200), nullable=False),
            sa.Column('category', sa.String(length=100), nullable=False),
            sa.Column('parameters', sa.JSON(), nullable=False),
            sa.Column('applicable_conditions', sa.JSON(), nullable=True),
            sa.Column('applicable_populations', sa.JSON(), nullable=True),
            sa.Column('source_reference', sa.String(length=500), nullable=True),
            sa.Column('year_published', sa.Integer(), nullable=True),
            sa.Column('evidence_level', sa.String(length=10), nullable=True),
            sa.Column('is_active', sa.Boolean(), server_default=sa.text('true')),
            sa.Column('version', sa.String(length=20), server_default=sa.text("'1.0'")),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('ix_clinical_guidelines_code', 'clinical_guidelines', ['code'], unique=True)
        op.create_index('ix_clinical_guidelines_organization', 'clinical_guidelines', ['organization'])
        op.create_index('ix_clinical_guidelines_category', 'clinical_guidelines', ['category'])

    if 'evidence_cache' not in existing:
        op.create_table(
            'evidence_cache',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('condition', sa.String(length=255), nullable=False),
            sa.Column('intervention', sa.String(length=255), nullable=False),
            sa.Column('lookup_key', sa.String(length=64), nullable=False, unique=True),
            sa.Column('results_json', sa.JSON(), nullable=False),
            sa.Column('result_count', sa.Integer(), server_default=sa.text('0')),
            sa.Column('evidence_level', sa.String(length=1), server_default=sa.text("'C'")),
            sa.Column('evidence_confidence', sa.String(length=20), server_default=sa.text("'Limited'")),
            sa.Column('sr_count', sa.Integer(), server_default=sa.text('0')),
            sa.Column('rct_count', sa.Integer(), server_default=sa.text('0')),
            sa.Column('prompt_text', sa.Text(), nullable=True),
            sa.Column('source', sa.String(length=20), server_default=sa.text("'pubmed'")),
            sa.Column('refreshed_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('is_active', sa.Boolean(), server_default=sa.text('true')),
        )
        op.create_index('ix_evidence_cache_condition', 'evidence_cache', ['condition'])
        op.create_index('ix_evidence_cache_intervention', 'evidence_cache', ['intervention'])
        op.create_index('ix_evidence_cache_lookup_key', 'evidence_cache', ['lookup_key'], unique=True)
        op.create_index('ix_evidence_cache_condition_intervention', 'evidence_cache', ['condition', 'intervention'])

    if 'evidence_retraction_log' not in existing:
        op.create_table(
            'evidence_retraction_log',
            sa.Column('id', UUID(as_uuid=True), primary_key=True),
            sa.Column('pmid', sa.String(length=20), nullable=False, unique=True),
            sa.Column('doi', sa.String(length=100), nullable=True),
            sa.Column('title', sa.Text(), nullable=True),
            sa.Column('authors', sa.Text(), nullable=True),
            sa.Column('journal', sa.String(length=255), nullable=True),
            sa.Column('original_pub_date', sa.DateTime(timezone=True), nullable=True),
            sa.Column('retraction_date', sa.DateTime(timezone=True), nullable=False),
            sa.Column('retraction_reason', sa.Text(), nullable=True),
            sa.Column('retraction_source', sa.String(length=50), nullable=False),
            sa.Column('retraction_pmid', sa.String(length=20), nullable=True),
            sa.Column('impacted_exercise_ids', sa.ARRAY(sa.String()), nullable=True),
            sa.Column('impacted_drug_interaction_ids', sa.ARRAY(sa.String()), nullable=True),
            sa.Column('impacted_guideline_chunk_ids', sa.ARRAY(sa.String()), nullable=True),
            sa.Column('impacted_safety_modifier_codes', sa.ARRAY(sa.String()), nullable=True),
            sa.Column('total_impacted_items', sa.Integer(), server_default=sa.text('0')),
            sa.Column('status', sa.String(length=20), server_default=sa.text("'SUSPENDED'")),
            sa.Column('auto_suspended_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('reviewed_by', sa.String(length=100), nullable=True),
            sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('review_notes', sa.Text(), nullable=True),
            sa.Column('replacement_evidence', sa.Text(), nullable=True),
            sa.Column('scan_batch_id', sa.String(length=50), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index('ix_evidence_retraction_log_pmid', 'evidence_retraction_log', ['pmid'], unique=True)

    if 'evidence_societies' not in existing:
        op.create_table(
            'evidence_societies',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('code', sa.String(length=50), nullable=False, unique=True),
            sa.Column('full_name', sa.String(length=300), nullable=False),
            sa.Column('category', sa.String(length=100), nullable=True),
            sa.Column('website_url', sa.String(length=500), nullable=True),
            sa.Column('applicable_specialties', sa.JSON(), nullable=True),
            sa.Column('is_whitelisted', sa.Boolean(), server_default=sa.text('true')),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('ix_evidence_societies_code', 'evidence_societies', ['code'], unique=True)

    if 'exercise_cache' not in existing:
        op.create_table(
            'exercise_cache',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('exercise_id', sa.String(length=100), nullable=False, unique=True),
            sa.Column('canonical_name', sa.String(length=300), nullable=False),
            sa.Column('display_name', sa.JSON(), nullable=True),
            sa.Column('specialty', sa.String(length=50), nullable=True),
            sa.Column('body_region', sa.String(length=50), nullable=True),
            sa.Column('icd11_codes', sa.JSON(), nullable=True),
            sa.Column('citing_societies', sa.JSON(), nullable=True),
            sa.Column('evidence_source', sa.Text(), nullable=True),
            sa.Column('quality_score', sa.Float(), server_default=sa.text('50.0')),
            sa.Column('times_used', sa.Integer(), server_default=sa.text('0')),
            sa.Column('times_approved', sa.Integer(), server_default=sa.text('0')),
            sa.Column('times_rejected', sa.Integer(), server_default=sa.text('0')),
            sa.Column('exercise_data', sa.JSON(), nullable=True),
            sa.Column('status', sa.String(length=20), server_default=sa.text("'pending'")),
            sa.Column('promoted_to_library', sa.Boolean(), server_default=sa.text('false')),
            sa.Column('approved_by', sa.Integer(), nullable=True),
            sa.Column('generated_by_provider', sa.String(length=50), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('ix_exercise_cache_exercise_id', 'exercise_cache', ['exercise_id'], unique=True)
        op.create_index('ix_exercise_cache_status', 'exercise_cache', ['status'])

    if 'exercise_form_rules' not in existing:
        op.create_table(
            'exercise_form_rules',
            sa.Column('id', UUID(as_uuid=True), primary_key=True),
            sa.Column('exercise_code', sa.String(length=50), nullable=False),
            sa.Column('exercise_name', sa.String(length=200), nullable=False),
            sa.Column('rule_id', sa.String(length=50), nullable=False, unique=True),
            sa.Column('rule_type', sa.String(length=30), nullable=False),
            sa.Column('landmark_a', sa.String(length=30), nullable=False),
            sa.Column('landmark_b', sa.String(length=30), nullable=True),
            sa.Column('landmark_c', sa.String(length=30), nullable=True),
            sa.Column('threshold_value', sa.Float(), nullable=False),
            sa.Column('tolerance', sa.Float(), server_default=sa.text('5.0')),
            sa.Column('comparison', sa.String(length=5), server_default=sa.text("'GT'")),
            sa.Column('severity', sa.String(length=10), server_default=sa.text("'YELLOW'")),
            sa.Column('alert_message', sa.Text(), nullable=False),
            sa.Column('clinical_rationale', sa.Text(), nullable=True),
            sa.Column('correction_cue', sa.Text(), nullable=False),
            sa.Column('check_phase', sa.String(length=20), server_default=sa.text("'ALWAYS'")),
            sa.Column('min_confidence', sa.Float(), server_default=sa.text('0.6')),
            sa.Column('auto_pause_exercise', sa.Boolean(), server_default=sa.text('false')),
            sa.Column('consecutive_violations_to_alert', sa.Integer(), server_default=sa.text('2')),
            sa.Column('evidence_source', sa.String(length=255), nullable=True),
            sa.Column('is_active', sa.Boolean(), server_default=sa.text('true')),
            sa.Column('applies_to_conditions', sa.ARRAY(sa.String()), nullable=True),
        )
        op.create_index('ix_exercise_form_rules_exercise_code', 'exercise_form_rules', ['exercise_code'])

    if 'exercise_library' not in existing:
        op.create_table(
            'exercise_library',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('exercise_id', sa.String(length=100), nullable=False, unique=True),
            sa.Column('canonical_name', sa.String(length=300), nullable=False),
            sa.Column('display_name', sa.JSON(), nullable=True),
            sa.Column('aliases', sa.JSON(), nullable=True),
            sa.Column('specialty', sa.String(length=50), nullable=False),
            sa.Column('body_system', sa.String(length=50), nullable=True),
            sa.Column('body_region', sa.String(length=50), nullable=True),
            sa.Column('category', sa.String(length=100), nullable=True),
            sa.Column('subcategory', sa.String(length=100), nullable=True),
            sa.Column('allowed_phases', sa.JSON(), nullable=True),
            sa.Column('applicable_conditions', sa.JSON(), nullable=True),
            sa.Column('contraindications', sa.JSON(), nullable=True),
            sa.Column('precautions', sa.JSON(), nullable=True),
            sa.Column('evidence_level', sa.String(length=10), nullable=True),
            sa.Column('evidence_source', sa.String(length=500), nullable=True),
            sa.Column('safety_level', sa.String(length=20), nullable=True),
            sa.Column('default_sets', sa.String(length=50), nullable=True),
            sa.Column('default_reps', sa.String(length=50), nullable=True),
            sa.Column('default_hold', sa.String(length=50), nullable=True),
            sa.Column('default_frequency', sa.String(length=100), nullable=True),
            sa.Column('progression_criteria', sa.Text(), nullable=True),
            sa.Column('video_url', sa.String(length=500), nullable=True),
            sa.Column('thumbnail_url', sa.String(length=500), nullable=True),
            sa.Column('equipment_needed', sa.JSON(), nullable=True),
            sa.Column('supervision_level', sa.String(length=50), nullable=True),
            sa.Column('source_registry', sa.String(length=50), nullable=True),
            sa.Column('quality_score', sa.Float(), server_default=sa.text('100.0')),
            sa.Column('times_used', sa.Integer(), server_default=sa.text('0')),
            sa.Column('is_active', sa.Boolean(), server_default=sa.text('true')),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('dosage_ranges', sa.JSON(), nullable=True),
            sa.Column('equipment_materials', sa.ARRAY(sa.String()), nullable=True),
            sa.Column('exercise_tags', sa.ARRAY(sa.String()), nullable=True),
        )
        op.create_index('ix_exercise_library_exercise_id', 'exercise_library', ['exercise_id'], unique=True)
        op.create_index('ix_exercise_library_specialty', 'exercise_library', ['specialty'])
        op.create_index('ix_exercise_library_body_region', 'exercise_library', ['body_region'])

    if 'feature_flags' not in existing:
        op.create_table(
            'feature_flags',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('name', sa.String(length=100), nullable=False, unique=True),
            sa.Column('description', sa.Text(), nullable=True),
            sa.Column('enabled', sa.Boolean(), nullable=False, server_default=sa.text('false')),
            sa.Column('rollout_percentage', sa.Float(), server_default=sa.text('0.0')),
            sa.Column('allowed_clinics', sa.Text(), nullable=True),
            sa.Column('allowed_users', sa.Text(), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('ix_feature_flags_name', 'feature_flags', ['name'], unique=True)

    if 'llm_usage_logs' not in existing:
        op.create_table(
            'llm_usage_logs',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('user_id', sa.Integer(), nullable=True),
            sa.Column('patient_id', sa.Integer(), nullable=True),
            sa.Column('provider', sa.String(length=50), nullable=False),
            sa.Column('model', sa.String(length=100), nullable=False),
            sa.Column('endpoint', sa.String(length=100), nullable=True),
            sa.Column('input_tokens', sa.Integer(), server_default=sa.text('0')),
            sa.Column('output_tokens', sa.Integer(), server_default=sa.text('0')),
            sa.Column('total_tokens', sa.Integer(), server_default=sa.text('0')),
            sa.Column('estimated_cost_usd', sa.Float(), server_default=sa.text('0.0')),
            sa.Column('latency_ms', sa.Integer(), server_default=sa.text('0')),
            sa.Column('success', sa.Boolean(), server_default=sa.text('true')),
            sa.Column('error_message', sa.Text(), nullable=True),
            sa.Column('engine_version', sa.String(length=20), nullable=True),
            sa.Column('failover_chain', sa.Text(), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('ix_llm_usage_logs_user_id', 'llm_usage_logs', ['user_id'])
        op.create_index('ix_llm_usage_logs_patient_id', 'llm_usage_logs', ['patient_id'])
        op.create_index('ix_llm_usage_logs_provider', 'llm_usage_logs', ['provider'])
        op.create_index('ix_llm_usage_logs_created_at', 'llm_usage_logs', ['created_at'])

    if 'medication_rules' not in existing:
        op.create_table(
            'medication_rules',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('drug_name', sa.String(length=100), nullable=False),
            sa.Column('drug_class', sa.String(length=100), nullable=False),
            sa.Column('constraints', sa.JSON(), nullable=False),
            sa.Column('exercise_flags', sa.JSON(), nullable=True),
            sa.Column('is_active', sa.Boolean(), server_default=sa.text('true')),
            sa.Column('source', sa.String(length=300), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('ix_medication_rules_drug_name', 'medication_rules', ['drug_name'])
        op.create_index('ix_medication_rules_drug_class', 'medication_rules', ['drug_class'])

    if 'pharmacogenomic_rules' not in existing:
        op.create_table(
            'pharmacogenomic_rules',
            sa.Column('id', UUID(as_uuid=True), primary_key=True),
            sa.Column('gene', sa.String(length=30), nullable=False),
            sa.Column('gene_variant', sa.String(length=50), nullable=False),
            sa.Column('drug_atc_code', sa.String(length=10), nullable=False),
            sa.Column('drug_name', sa.String(length=100), nullable=False),
            sa.Column('risk_level', sa.String(length=20), nullable=False),
            sa.Column('interaction_type', sa.String(length=30), nullable=False),
            sa.Column('clinical_consequence', sa.Text(), nullable=False),
            sa.Column('recommendation_if_known', sa.Text(), nullable=False),
            sa.Column('recommendation_if_unknown', sa.Text(), nullable=False),
            sa.Column('exercise_impact', sa.Text(), nullable=True),
            sa.Column('dose_adjustment', sa.String(length=100), nullable=True),
            sa.Column('alternative_drugs', sa.ARRAY(sa.String()), nullable=True),
            sa.Column('cpic_guideline_id', sa.String(length=50), nullable=True),
            sa.Column('evidence_source', sa.Text(), nullable=False),
            sa.Column('evidence_tier', sa.Integer(), server_default=sa.text('1')),
            sa.Column('populations_at_risk', sa.ARRAY(sa.String()), nullable=True),
            sa.Column('is_active', sa.Boolean(), server_default=sa.text('true')),
        )
        op.create_index('ix_pharmacogenomic_rules_gene', 'pharmacogenomic_rules', ['gene'])
        op.create_index('ix_pharmacogenomic_rules_drug_atc_code', 'pharmacogenomic_rules', ['drug_atc_code'])

    if 'plan_generation_cache' not in existing:
        op.create_table(
            'plan_generation_cache',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('idempotency_key', sa.String(length=32), nullable=False, unique=True),
            sa.Column('user_id', sa.Integer(), nullable=False),
            sa.Column('response_json', sa.Text(), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index('ix_plan_generation_cache_idempotency_key', 'plan_generation_cache', ['idempotency_key'], unique=True)
        op.create_index('ix_plan_generation_cache_user_id', 'plan_generation_cache', ['user_id'])
        op.create_index('ix_plan_generation_cache_expires_at', 'plan_generation_cache', ['expires_at'])
        op.create_index('ix_plan_cache_key_expires', 'plan_generation_cache', ['idempotency_key', 'expires_at'])

    if 'safety_rules' not in existing:
        op.create_table(
            'safety_rules',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('rule_code', sa.String(length=100), nullable=False, unique=True),
            sa.Column('name', sa.String(length=200), nullable=False),
            sa.Column('triggers', sa.JSON(), nullable=False),
            sa.Column('verdict', sa.String(length=20), nullable=False),
            sa.Column('severity', sa.String(length=20), nullable=False),
            sa.Column('escalation', sa.Text(), nullable=False),
            sa.Column('source', sa.String(length=300), nullable=True),
            sa.Column('version', sa.String(length=20), server_default=sa.text("'1.0.0'")),
            sa.Column('is_active', sa.Boolean(), server_default=sa.text('true')),
            sa.Column('can_be_removed', sa.Boolean(), server_default=sa.text('false')),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('ix_safety_rules_rule_code', 'safety_rules', ['rule_code'], unique=True)

    if 'sync_versions' not in existing:
        op.create_table(
            'sync_versions',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('table_name', sa.String(length=100), nullable=False),
            sa.Column('record_id', sa.Integer(), nullable=False),
            sa.Column('operation', sa.String(length=10), nullable=False),
            sa.Column('version', sa.Integer(), nullable=False),
            sa.Column('data_hash', sa.String(length=64), nullable=True),
            sa.Column('user_id', sa.Integer(), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('ix_sync_versions_table_name', 'sync_versions', ['table_name'])
        op.create_index('ix_sync_versions_version', 'sync_versions', ['version'])

    if 'user_sessions' not in existing:
        op.create_table(
            'user_sessions',
            sa.Column('id', sa.String(), primary_key=True),
            sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
            sa.Column('refresh_token_hash', sa.Text(), nullable=True),
            sa.Column('refresh_token_jti', sa.Text(), nullable=True),
            sa.Column('refresh_token_expires_at', sa.Text(), nullable=True),
            sa.Column('created_at', sa.Text(), nullable=True),
            sa.Column('last_used_at', sa.Text(), nullable=True),
            sa.Column('revoked_at', sa.Text(), nullable=True),
            sa.Column('user_agent', sa.Text(), nullable=True),
            sa.Column('ip', sa.Text(), nullable=True),
            sa.Column('device_label', sa.Text(), nullable=True),
        )
        op.create_index('ix_user_sessions_user_id', 'user_sessions', ['user_id'])

    # ================================================================
    # TIER 2: Tables with FKs to pre-existing tables only
    #         (users, patients, rehab_plans already exist)
    # ================================================================

    if 'alerts' not in existing:
        op.create_table(
            'alerts',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id'), nullable=False),
            sa.Column('type', sa.String(length=50), nullable=False),
            sa.Column('severity', sa.String(length=20), server_default=sa.text("'medium'")),
            sa.Column('message', sa.Text(), nullable=False),
            sa.Column('is_resolved', sa.Boolean(), server_default=sa.text('false')),
            sa.Column('created_at', sa.DateTime(), nullable=True),
            sa.Column('acknowledged_at', sa.DateTime(), nullable=True),
            sa.Column('acknowledged_by', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
            sa.Column('resolved_at', sa.DateTime(), nullable=True),
            sa.Column('resolved_by', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        )
        op.create_index('ix_alerts_patient_id', 'alerts', ['patient_id'])

    if 'caregiver_links' not in existing:
        op.create_table(
            'caregiver_links',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id'), nullable=False),
            sa.Column('caregiver_user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
            sa.Column('caregiver_name', sa.String(length=100), nullable=False),
            sa.Column('caregiver_phone', sa.String(length=20), nullable=True),
            sa.Column('caregiver_email', sa.String(length=255), nullable=True),
            sa.Column('relation_type', sa.String(length=50), nullable=True),
            sa.Column('can_view_progress', sa.Boolean(), server_default=sa.text('true')),
            sa.Column('can_view_exercises', sa.Boolean(), server_default=sa.text('true')),
            sa.Column('can_view_pain_reports', sa.Boolean(), server_default=sa.text('true')),
            sa.Column('can_receive_alerts', sa.Boolean(), server_default=sa.text('true')),
            sa.Column('can_message_doctor', sa.Boolean(), server_default=sa.text('false')),
            sa.Column('invite_token', sa.String(length=64), unique=True, nullable=True),
            sa.Column('invite_sent_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('accepted_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('is_active', sa.Boolean(), server_default=sa.text('true')),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('ix_caregiver_links_patient_id', 'caregiver_links', ['patient_id'])

    if 'doctor_patient' not in existing:
        op.create_table(
            'doctor_patient',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id'), nullable=False),
            sa.Column('doctor_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
            sa.Column('role', sa.String(), nullable=False, server_default=sa.text("'specialist'")),
            sa.Column('status', sa.String(), server_default=sa.text("'active'")),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )

    if 'patient_medications' not in existing:
        op.create_table(
            'patient_medications',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id', ondelete='SET NULL'), nullable=False),
            sa.Column('drug_name', sa.String(length=200), nullable=False),
            sa.Column('drug_generic_name', sa.String(length=200), nullable=True),
            sa.Column('drug_class', sa.String(length=100), nullable=True),
            sa.Column('dose', sa.String(length=100), nullable=True),
            sa.Column('frequency', sa.String(length=100), nullable=True),
            sa.Column('route', sa.String(length=50), nullable=True),
            sa.Column('intended_indication', sa.String(length=200), nullable=True),
            sa.Column('indication_status', sa.String(length=50), server_default=sa.text("'unverified'")),
            sa.Column('guideline_supported', sa.Boolean(), nullable=True),
            sa.Column('supporting_guidelines', sa.Text(), nullable=True),
            sa.Column('evidence_strength', sa.String(length=50), nullable=True),
            sa.Column('affects_exercise_tolerance', sa.Boolean(), server_default=sa.text('false')),
            sa.Column('exercise_tolerance_notes', sa.Text(), nullable=True),
            sa.Column('affects_heart_rate', sa.Boolean(), server_default=sa.text('false')),
            sa.Column('affects_blood_pressure', sa.Boolean(), server_default=sa.text('false')),
            sa.Column('cardiovascular_notes', sa.Text(), nullable=True),
            sa.Column('affects_balance', sa.Boolean(), server_default=sa.text('false')),
            sa.Column('fall_risk_notes', sa.Text(), nullable=True),
            sa.Column('affects_bleeding_risk', sa.Boolean(), server_default=sa.text('false')),
            sa.Column('bleeding_risk_notes', sa.Text(), nullable=True),
            sa.Column('affects_healing', sa.Boolean(), server_default=sa.text('false')),
            sa.Column('healing_notes', sa.Text(), nullable=True),
            sa.Column('rehab_risk_level', sa.String(length=20), server_default=sa.text("'low'")),
            sa.Column('rehab_precautions', sa.Text(), nullable=True),
            sa.Column('monitoring_parameters', sa.Text(), nullable=True),
            sa.Column('red_flags', sa.Text(), nullable=True),
            sa.Column('patient_explanation', sa.Text(), nullable=True),
            sa.Column('patient_watch_for', sa.Text(), nullable=True),
            sa.Column('is_active', sa.Boolean(), server_default=sa.text('true')),
            sa.Column('start_date', sa.DateTime(timezone=True), nullable=True),
            sa.Column('end_date', sa.DateTime(timezone=True), nullable=True),
            sa.Column('entered_by', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('ix_patient_medications_patient_id', 'patient_medications', ['patient_id'])

    if 'plan_exercises' not in existing:
        op.create_table(
            'plan_exercises',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('plan_id', sa.Integer(), sa.ForeignKey('rehab_plans.id', ondelete='CASCADE'), nullable=False),
            sa.Column('exercise_name', sa.String(length=200), nullable=False),
            sa.Column('exercise_id', sa.String(length=100), nullable=False),
            sa.Column('exercise_description', sa.Text(), nullable=True),
            sa.Column('target_area', sa.String(length=100), nullable=True),
            sa.Column('video_url', sa.String(length=500), nullable=True),
            sa.Column('thumbnail_url', sa.String(length=500), nullable=True),
            sa.Column('video_source', sa.String(length=200), nullable=True),
            sa.Column('video_evidence_level', sa.String(length=20), nullable=True),
            sa.Column('exercise_video_id', sa.Integer(), sa.ForeignKey('exercise_videos.id'), nullable=True),
            sa.Column('applicable_conditions', JSONB(), nullable=True),
            sa.Column('evidence_source', sa.String(length=500), nullable=True),
            sa.Column('evidence_level', sa.String(length=10), nullable=True),
            sa.Column('safety_level', sa.String(length=20), nullable=True),
            sa.Column('body_system', sa.String(length=50), nullable=True),
            sa.Column('body_region', sa.String(length=50), nullable=True),
            sa.Column('sets', sa.Integer(), server_default=sa.text('3')),
            sa.Column('reps', sa.Integer(), server_default=sa.text('10')),
            sa.Column('hold_seconds', sa.Integer(), nullable=True),
            sa.Column('duration_minutes', sa.Integer(), nullable=True),
            sa.Column('frequency', sa.String(length=50), server_default=sa.text("'daily'")),
            sa.Column('stop_if_pain_exceeds', sa.Integer(), server_default=sa.text('7')),
            sa.Column('precautions', sa.Text(), nullable=True),
            sa.Column('contraindications', sa.Text(), nullable=True),
            sa.Column('sort_order', sa.Integer(), server_default=sa.text('0')),
            sa.Column('is_active', sa.Boolean(), server_default=sa.text('true')),
            sa.Column('auto_adjust_enabled', sa.Boolean(), server_default=sa.text('false')),
            sa.Column('min_sets', sa.Integer(), nullable=True),
            sa.Column('max_sets', sa.Integer(), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('ix_plan_exercises_plan_id', 'plan_exercises', ['plan_id'])
        op.create_index('ix_plan_exercises_exercise_id', 'plan_exercises', ['exercise_id'])

    if 'rehab_phases' not in existing:
        op.create_table(
            'rehab_phases',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('plan_id', sa.Integer(), sa.ForeignKey('rehab_plans.id', ondelete='CASCADE'), nullable=False),
            sa.Column('phase_number', sa.Integer(), nullable=False),
            sa.Column('phase_name', sa.String(length=100), nullable=False),
            sa.Column('clinical_goals', sa.Text(), nullable=True),
            sa.Column('entry_criteria', sa.Text(), nullable=True),
            sa.Column('exit_criteria', sa.Text(), nullable=True),
            sa.Column('regression_criteria', sa.Text(), nullable=True),
            sa.Column('expected_duration_days', sa.Integer(), nullable=True),
            sa.Column('min_duration_days', sa.Integer(), nullable=True),
            sa.Column('max_duration_days', sa.Integer(), nullable=True),
            sa.Column('allowed_interventions', sa.Text(), nullable=True),
            sa.Column('prohibited_interventions', sa.Text(), nullable=True),
            sa.Column('max_pain_threshold', sa.Integer(), server_default=sa.text('5')),
            sa.Column('max_load_percentage', sa.Float(), server_default=sa.text('100.0')),
            sa.Column('is_current', sa.Boolean(), server_default=sa.text('false')),
            sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('ix_rehab_phases_plan_id', 'rehab_phases', ['plan_id'])

    if 'outcome_assessments' not in existing:
        op.create_table(
            'outcome_assessments',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id'), nullable=False),
            sa.Column('plan_id', sa.Integer(), sa.ForeignKey('rehab_plans.id'), nullable=True),
            sa.Column('assessed_by', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
            sa.Column('assessment_type', sa.String(length=50), nullable=False),
            sa.Column('assessment_tool', sa.String(length=100), nullable=True),
            sa.Column('score_value', sa.Float(), nullable=False),
            sa.Column('score_max', sa.Float(), nullable=True),
            sa.Column('score_unit', sa.String(length=20), nullable=True),
            sa.Column('body_region', sa.String(length=50), nullable=True),
            sa.Column('side', sa.String(length=10), nullable=True),
            sa.Column('notes', sa.Text(), nullable=True),
            sa.Column('assessed_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('ix_outcome_assessments_patient_id', 'outcome_assessments', ['patient_id'])

    if 'progress_snapshots' not in existing:
        op.create_table(
            'progress_snapshots',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id'), nullable=False),
            sa.Column('plan_id', sa.Integer(), sa.ForeignKey('rehab_plans.id'), nullable=True),
            sa.Column('week_number', sa.Integer(), nullable=False),
            sa.Column('phase_number', sa.Integer(), nullable=True),
            sa.Column('snapshot_date', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('exercises_prescribed', sa.Integer(), server_default=sa.text('0')),
            sa.Column('exercises_completed', sa.Integer(), server_default=sa.text('0')),
            sa.Column('compliance_rate', sa.Float(), server_default=sa.text('0.0')),
            sa.Column('avg_pain_score', sa.Float(), nullable=True),
            sa.Column('max_pain_score', sa.Float(), nullable=True),
            sa.Column('pain_trend', sa.String(length=20), nullable=True),
            sa.Column('functional_score', sa.Float(), nullable=True),
            sa.Column('functional_tool', sa.String(length=50), nullable=True),
            sa.Column('doctor_rating', sa.String(length=20), nullable=True),
            sa.Column('doctor_notes', sa.Text(), nullable=True),
            sa.Column('ai_insights', sa.Text(), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('ix_progress_snapshots_patient_id', 'progress_snapshots', ['patient_id'])

    if 'plan_visibility_rules' not in existing:
        op.create_table(
            'plan_visibility_rules',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('plan_id', sa.Integer(), sa.ForeignKey('rehab_plans.id', ondelete='CASCADE'), nullable=False),
            sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id', ondelete='CASCADE'), nullable=False),
            sa.Column('preview_days', sa.Integer(), server_default=sa.text('7')),
            sa.Column('show_today', sa.Boolean(), server_default=sa.text('true')),
            sa.Column('show_rest_days', sa.Boolean(), server_default=sa.text('true')),
            sa.Column('current_unlocked_phase', sa.Integer(), server_default=sa.text('1')),
            sa.Column('phase_unlock_mode', sa.String(length=30), server_default=sa.text("'doctor_gate'")),
            sa.Column('min_adherence_to_unlock', sa.Integer(), server_default=sa.text('70')),
            sa.Column('min_days_in_phase', sa.Integer(), server_default=sa.text('7')),
            sa.Column('require_doctor_approval', sa.Boolean(), server_default=sa.text('true')),
            sa.Column('auto_lock_on_red_flag', sa.Boolean(), server_default=sa.text('true')),
            sa.Column('is_locked', sa.Boolean(), server_default=sa.text('false')),
            sa.Column('lock_reason', sa.String(length=300), nullable=True),
            sa.Column('locked_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('locked_by', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
            sa.Column('locked_phase_message', sa.String(length=500), server_default=sa.text("'Next phase unlocks after your doctor reviews your progress'")),
            sa.Column('future_content_message', sa.String(length=500), server_default=sa.text("'Your plan adapts based on your performance'")),
            sa.Column('rest_day_message', sa.String(length=300), server_default=sa.text("'Recovery day - rest is part of healing'")),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('ix_plan_visibility_rules_plan_id', 'plan_visibility_rules', ['plan_id'])
        op.create_index('ix_plan_visibility_rules_patient_id', 'plan_visibility_rules', ['patient_id'])

    if 'teleconsult_sessions' not in existing:
        op.create_table(
            'teleconsult_sessions',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('doctor_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
            sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id'), nullable=False),
            sa.Column('session_code', sa.String(length=20), nullable=False, unique=True),
            sa.Column('title', sa.String(length=200), nullable=True),
            sa.Column('scheduled_at', sa.DateTime(timezone=True), nullable=False),
            sa.Column('duration_minutes', sa.Integer(), server_default=sa.text('30')),
            sa.Column('timezone', sa.String(length=50), server_default=sa.text("'UTC'")),
            sa.Column('status', sa.String(length=20), server_default=sa.text("'scheduled'")),
            sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('actual_duration_minutes', sa.Integer(), nullable=True),
            sa.Column('platform', sa.String(length=50), server_default=sa.text("'jitsi'")),
            sa.Column('room_url', sa.String(length=500), nullable=True),
            sa.Column('is_recorded', sa.Boolean(), server_default=sa.text('false')),
            sa.Column('recording_url', sa.String(length=500), nullable=True),
            sa.Column('recording_consent', sa.Boolean(), server_default=sa.text('false')),
            sa.Column('doctor_notes', sa.Text(), nullable=True),
            sa.Column('patient_feedback', sa.Text(), nullable=True),
            sa.Column('patient_rating', sa.Integer(), nullable=True),
            sa.Column('plan_modified', sa.Boolean(), server_default=sa.text('false')),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('ix_teleconsult_sessions_doctor_id', 'teleconsult_sessions', ['doctor_id'])
        op.create_index('ix_teleconsult_sessions_patient_id', 'teleconsult_sessions', ['patient_id'])

    if 'teleconsult_availability' not in existing:
        op.create_table(
            'teleconsult_availability',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('doctor_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
            sa.Column('day_of_week', sa.Integer(), nullable=False),
            sa.Column('start_time', sa.String(length=5), nullable=False),
            sa.Column('end_time', sa.String(length=5), nullable=False),
            sa.Column('slot_duration_minutes', sa.Integer(), server_default=sa.text('30')),
            sa.Column('is_active', sa.Boolean(), server_default=sa.text('true')),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('ix_teleconsult_availability_doctor_id', 'teleconsult_availability', ['doctor_id'])

    # ================================================================
    # TIER 3: Tables with FKs to tables created in THIS migration
    # ================================================================

    if 'daily_tasks' not in existing:
        op.create_table(
            'daily_tasks',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id', ondelete='CASCADE'), nullable=False),
            sa.Column('plan_id', sa.Integer(), sa.ForeignKey('rehab_plans.id', ondelete='CASCADE'), nullable=False),
            sa.Column('plan_exercise_id', sa.Integer(), sa.ForeignKey('plan_exercises.id', ondelete='CASCADE'), nullable=False),
            sa.Column('scheduled_date', sa.Date(), nullable=False),
            sa.Column('exercise_name', sa.String(length=200), nullable=False),
            sa.Column('exercise_description', sa.Text(), nullable=True),
            sa.Column('prescribed_sets', sa.Integer(), server_default=sa.text('3')),
            sa.Column('prescribed_reps', sa.Integer(), server_default=sa.text('10')),
            sa.Column('prescribed_hold_seconds', sa.Integer(), nullable=True),
            sa.Column('prescribed_duration_minutes', sa.Integer(), nullable=True),
            sa.Column('exercise_video_url', sa.String(length=500), nullable=True),
            sa.Column('exercise_thumbnail_url', sa.String(length=500), nullable=True),
            sa.Column('video_source', sa.String(length=200), nullable=True),
            sa.Column('video_evidence_level', sa.String(length=20), nullable=True),
            sa.Column('stop_if_pain_exceeds', sa.Integer(), server_default=sa.text('7')),
            sa.Column('precautions', sa.Text(), nullable=True),
            sa.Column('contraindications', sa.Text(), nullable=True),
            sa.Column('status', sa.String(length=20), server_default=sa.text("'pending'")),
            sa.Column('completed_sets', sa.Integer(), nullable=True),
            sa.Column('completed_reps', sa.Integer(), nullable=True),
            sa.Column('pain_level_before', sa.Integer(), nullable=True),
            sa.Column('pain_level_after', sa.Integer(), nullable=True),
            sa.Column('difficulty_rating', sa.Integer(), nullable=True),
            sa.Column('patient_notes', sa.Text(), nullable=True),
            sa.Column('red_flag_triggered', sa.Boolean(), server_default=sa.text('false')),
            sa.Column('red_flag_reason', sa.String(length=300), nullable=True),
            sa.Column('red_flag_acknowledged', sa.Boolean(), server_default=sa.text('false')),
            sa.Column('red_flag_acknowledged_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('ai_adjusted', sa.Boolean(), server_default=sa.text('false')),
            sa.Column('adjustment_reason', sa.String(length=200), nullable=True),
            sa.Column('original_sets', sa.Integer(), nullable=True),
            sa.Column('original_reps', sa.Integer(), nullable=True),
            sa.Column('offline_completed', sa.Boolean(), server_default=sa.text('false')),
            sa.Column('offline_sync_id', sa.String(length=100), nullable=True),
            sa.Column('synced_at', sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index('ix_daily_tasks_patient_id', 'daily_tasks', ['patient_id'])
        op.create_index('ix_daily_tasks_plan_id', 'daily_tasks', ['plan_id'])
        op.create_index('ix_daily_tasks_plan_exercise_id', 'daily_tasks', ['plan_exercise_id'])
        op.create_index('ix_daily_tasks_scheduled_date', 'daily_tasks', ['scheduled_date'])
        op.create_index('ix_daily_tasks_status', 'daily_tasks', ['status'])
        op.create_index('ix_daily_tasks_red_flag_triggered', 'daily_tasks', ['red_flag_triggered'])
        op.create_index('ix_daily_tasks_patient_date', 'daily_tasks', ['patient_id', 'scheduled_date'])

    if 'caregiver_alerts' not in existing:
        op.create_table(
            'caregiver_alerts',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('caregiver_link_id', sa.Integer(), sa.ForeignKey('caregiver_links.id'), nullable=False),
            sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id'), nullable=False),
            sa.Column('alert_type', sa.String(length=50), nullable=False),
            sa.Column('severity', sa.String(length=20), server_default=sa.text("'info'")),
            sa.Column('title', sa.String(length=200), nullable=False),
            sa.Column('message', sa.Text(), nullable=False),
            sa.Column('sent_via', sa.String(length=20), nullable=True),
            sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('read_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('ix_caregiver_alerts_caregiver_link_id', 'caregiver_alerts', ['caregiver_link_id'])

    if 'compliance_logs' not in existing:
        op.create_table(
            'compliance_logs',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id'), nullable=False),
            sa.Column('task_id', sa.Integer(), sa.ForeignKey('daily_tasks.id'), nullable=True),
            sa.Column('plan_id', sa.Integer(), sa.ForeignKey('rehab_plans.id'), nullable=True),
            sa.Column('scheduled_date', sa.DateTime(timezone=True), nullable=False),
            sa.Column('exercise_name', sa.String(length=200), nullable=True),
            sa.Column('prescribed_sets', sa.Integer(), nullable=True),
            sa.Column('prescribed_reps', sa.Integer(), nullable=True),
            sa.Column('completed', sa.Boolean(), server_default=sa.text('false')),
            sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('actual_sets', sa.Integer(), nullable=True),
            sa.Column('actual_reps', sa.Integer(), nullable=True),
            sa.Column('pain_before', sa.Integer(), nullable=True),
            sa.Column('pain_after', sa.Integer(), nullable=True),
            sa.Column('difficulty_rating', sa.Integer(), nullable=True),
            sa.Column('patient_notes', sa.Text(), nullable=True),
            sa.Column('video_watched', sa.Boolean(), server_default=sa.text('false')),
            sa.Column('video_watch_duration', sa.Integer(), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('ix_compliance_logs_patient_id', 'compliance_logs', ['patient_id'])

    if 'teleconsult_reminders' not in existing:
        op.create_table(
            'teleconsult_reminders',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('session_id', sa.Integer(), sa.ForeignKey('teleconsult_sessions.id'), nullable=False),
            sa.Column('recipient_type', sa.String(length=20), nullable=False),
            sa.Column('recipient_id', sa.Integer(), nullable=False),
            sa.Column('remind_before_minutes', sa.Integer(), server_default=sa.text('30')),
            sa.Column('scheduled_for', sa.DateTime(timezone=True), nullable=False),
            sa.Column('sent', sa.Boolean(), server_default=sa.text('false')),
            sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('sent_via', sa.String(length=20), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )


def downgrade() -> None:
    """Drop the 32 catch-up tables in reverse dependency order."""
    # Tier 3 first (depend on Tier 2)
    op.drop_table('teleconsult_reminders')
    op.drop_table('compliance_logs')
    op.drop_table('caregiver_alerts')
    op.drop_table('daily_tasks')
    # Tier 2 (depend on pre-existing tables)
    op.drop_table('teleconsult_availability')
    op.drop_table('teleconsult_sessions')
    op.drop_table('plan_visibility_rules')
    op.drop_table('progress_snapshots')
    op.drop_table('outcome_assessments')
    op.drop_table('rehab_phases')
    op.drop_table('plan_exercises')
    op.drop_table('patient_medications')
    op.drop_table('doctor_patient')
    op.drop_table('caregiver_links')
    op.drop_table('alerts')
    # Tier 1 (independent)
    op.drop_table('user_sessions')
    op.drop_table('sync_versions')
    op.drop_table('safety_rules')
    op.drop_table('plan_generation_cache')
    op.drop_table('pharmacogenomic_rules')
    op.drop_table('medication_rules')
    op.drop_table('llm_usage_logs')
    op.drop_table('feature_flags')
    op.drop_table('exercise_library')
    op.drop_table('exercise_form_rules')
    op.drop_table('exercise_cache')
    op.drop_table('evidence_societies')
    op.drop_table('evidence_retraction_log')
    op.drop_table('evidence_cache')
    op.drop_table('clinical_guidelines')
    op.drop_table('condition_society_map')
    op.drop_table('clinics')
