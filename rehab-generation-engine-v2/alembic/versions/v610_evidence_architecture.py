# ============================================================================
# WARNING: MEGA-MIGRATION - 34 tables, 720 lines, 42KB
# ============================================================================
# This migration creates the entire v6.1 Evidence Architecture in one step.
# It has ALREADY RUN on production. DO NOT split or modify retroactively.
# Future migrations should be =5 tables each for safe rollback.
# ============================================================================
"""
v6.1 Evidence-Based Architecture — 20 new tables (drug safety, guidelines, evidence ledger, fallbacks)
Tables that already exist in DB are skipped safely.

Revision ID: v610_evidence_architecture
Revises: d75ce81638aa
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID, ARRAY
from sqlalchemy import inspect

revision = 'v610_evidence_architecture'
down_revision = 'd75ce81638aa'
branch_labels = None
depends_on = None


def _table_exists(name):
    bind = op.get_bind()
    inspector = inspect(bind)
    return name in inspector.get_table_names()


def upgrade():
    # Table 1: drug_local_aliases
    if not _table_exists('drug_local_aliases'):
        op.create_table('drug_local_aliases',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('local_name', sa.String(255), nullable=False),
            sa.Column('local_name_normalized', sa.String(255), nullable=False),
            sa.Column('international_ingredient', sa.String(255), nullable=False),
            sa.Column('rxcui', sa.Integer(), nullable=True),
            sa.Column('atc_code', sa.String(10), nullable=False),
            sa.Column('drug_class', sa.String(50), nullable=True),
            sa.Column('country', sa.String(5), server_default='UZ'),
            sa.Column('common_doses', ARRAY(sa.String()), nullable=True),
            sa.Column('us_marketed', sa.Boolean(), server_default='false'),
            sa.Column('is_verified', sa.Boolean(), server_default='false'),
            sa.Column('verified_by', sa.String(100), nullable=True),
            sa.Column('version', sa.Integer(), server_default='1'),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('idx_alias_norm', 'drug_local_aliases', ['local_name_normalized'])
        op.create_index('idx_alias_atc', 'drug_local_aliases', ['atc_code'])

    # Table 2: drug_exercise_interactions
    if not _table_exists('drug_exercise_interactions'):
        op.create_table('drug_exercise_interactions',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('drug_class_code', sa.String(10), nullable=False),
            sa.Column('drug_class_name', sa.String(100), nullable=False),
            sa.Column('interaction_type', sa.String(20), nullable=False),
            sa.Column('modification_rule', sa.Text(), nullable=False),
            sa.Column('excluded_exercise_tags', ARRAY(sa.String()), nullable=False, server_default='{}'),
            sa.Column('modified_dose_rules', sa.JSON(), nullable=True),
            sa.Column('priority', sa.Integer(), server_default='100'),
            sa.Column('evidence_source', sa.String(255), nullable=False),
            sa.Column('evidence_tier', sa.Integer(), nullable=False, server_default='2'),
            sa.Column('version', sa.Integer(), server_default='1'),
            sa.Column('last_reviewed', sa.Date(), nullable=False),
            sa.Column('reviewed_by', sa.String(100), nullable=True),
            sa.Column('is_active', sa.Boolean(), server_default='true'),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('idx_dei_class', 'drug_exercise_interactions', ['drug_class_code'])

    # Table 3: drug_specific_overrides
    if not _table_exists('drug_specific_overrides'):
        op.create_table('drug_specific_overrides',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('rxcui', sa.Integer(), nullable=True),
            sa.Column('atc_code', sa.String(10), nullable=False),
            sa.Column('drug_name', sa.String(255), nullable=False),
            sa.Column('override_type', sa.String(20), nullable=False),
            sa.Column('override_rule', sa.Text(), nullable=False),
            sa.Column('overrides_class_rule', sa.Integer(), sa.ForeignKey('drug_exercise_interactions.id'), nullable=True),
            sa.Column('priority', sa.Integer(), server_default='10'),
            sa.Column('evidence_source', sa.String(255), nullable=True),
            sa.Column('version', sa.Integer(), server_default='1'),
            sa.Column('is_active', sa.Boolean(), server_default='true'),
        )
        op.create_index('idx_dso_atc', 'drug_specific_overrides', ['atc_code'])

    # Table 4: rehab_ddi_pairs
    if not _table_exists('rehab_ddi_pairs'):
        op.create_table('rehab_ddi_pairs',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('drug_class_a', sa.String(10), nullable=False),
            sa.Column('drug_class_b', sa.String(10), nullable=False),
            sa.Column('rehab_impact', sa.String(50), nullable=False),
            sa.Column('severity', sa.String(20), nullable=False),
            sa.Column('exercise_implication', sa.Text(), nullable=False),
            sa.Column('modification_action', sa.Text(), nullable=False),
            sa.Column('chain_group', sa.String(30), nullable=True),
            sa.Column('evidence_source', sa.String(255), nullable=True),
            sa.Column('version', sa.Integer(), server_default='1'),
            sa.Column('is_active', sa.Boolean(), server_default='true'),
            sa.UniqueConstraint('drug_class_a', 'drug_class_b', name='uq_ddi_pair'),
        )

    # Table 5: clinical_safety_modifiers
    if not _table_exists('clinical_safety_modifiers'):
        op.create_table('clinical_safety_modifiers',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('modifier_code', sa.String(20), nullable=False, unique=True),
            sa.Column('trigger_condition', sa.Text(), nullable=False),
            sa.Column('restriction_type', sa.String(20), nullable=False),
            sa.Column('modification_rule', sa.Text(), nullable=False),
            sa.Column('excluded_exercise_tags', ARRAY(sa.String()), nullable=True),
            sa.Column('required_exercise_tags', ARRAY(sa.String()), nullable=True),
            sa.Column('applies_to_phases', ARRAY(sa.String()), nullable=True),
            sa.Column('evidence_source', sa.String(255), nullable=True),
            sa.Column('evidence_tier', sa.Integer(), server_default='2'),
            sa.Column('version', sa.Integer(), server_default='1'),
            sa.Column('last_reviewed', sa.Date(), nullable=True),
            sa.Column('reviewed_by', sa.String(100), nullable=True),
            sa.Column('is_active', sa.Boolean(), server_default='true'),
        )

    # Table 6: comorbidity_synergy_rules
    if not _table_exists('comorbidity_synergy_rules'):
        op.create_table('comorbidity_synergy_rules',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('condition_a_icd10', sa.String(10), nullable=False),
            sa.Column('condition_b_icd10', sa.String(10), nullable=False),
            sa.Column('condition_c_icd10', sa.String(10), nullable=True),
            sa.Column('synergy_effect', sa.String(50), nullable=False),
            sa.Column('additional_restrictions', sa.Text(), nullable=False),
            sa.Column('excluded_exercise_tags', ARRAY(sa.String()), nullable=True),
            sa.Column('required_exercise_tags', ARRAY(sa.String()), nullable=True),
            sa.Column('max_session_minutes', sa.Integer(), nullable=True),
            sa.Column('max_rpe', sa.Integer(), nullable=True),
            sa.Column('evidence_source', sa.String(255), nullable=True),
            sa.Column('version', sa.Integer(), server_default='1'),
            sa.Column('is_active', sa.Boolean(), server_default='true'),
        )

    # Table 7: drug_washout_periods
    if not _table_exists('drug_washout_periods'):
        op.create_table('drug_washout_periods',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('drug_class_code', sa.String(10), nullable=True),
            sa.Column('rxcui', sa.Integer(), nullable=True),
            sa.Column('washout_days', sa.Integer(), nullable=False),
            sa.Column('restrictions_during_washout', sa.Text(), nullable=False),
            sa.Column('excluded_exercise_tags_washout', ARRAY(sa.String()), nullable=True),
            sa.Column('pharmacological_basis', sa.Text(), nullable=True),
            sa.Column('evidence_source', sa.String(255), nullable=True),
            sa.Column('version', sa.Integer(), server_default='1'),
            sa.Column('is_active', sa.Boolean(), server_default='true'),
        )

    # Table 8: drug_diagnosis_alerts
    if not _table_exists('drug_diagnosis_alerts'):
        op.create_table('drug_diagnosis_alerts',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('alert_type', sa.String(20), nullable=False),
            sa.Column('drug_class_code', sa.String(10), nullable=True),
            sa.Column('rxcui', sa.Integer(), nullable=True),
            sa.Column('diagnosis_icd10', sa.String(10), nullable=False),
            sa.Column('severity', sa.String(10), nullable=False),
            sa.Column('alert_title', sa.Text(), nullable=False),
            sa.Column('clinical_explanation', sa.Text(), nullable=False),
            sa.Column('patient_risk_factors', sa.Text(), nullable=True),
            sa.Column('rehab_impact', sa.Text(), nullable=False),
            sa.Column('evidence_sources', ARRAY(sa.String()), nullable=False),
            sa.Column('alternative_drugs', sa.Text(), nullable=True),
            sa.Column('recommended_action', sa.Text(), nullable=False),
            sa.Column('evidence_tier', sa.Integer(), server_default='1'),
            sa.Column('version', sa.Integer(), server_default='1'),
            sa.Column('is_active', sa.Boolean(), server_default='true'),
        )

    # Table 9: valid_indications
    if not _table_exists('valid_indications'):
        op.create_table('valid_indications',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('rxcui', sa.Integer(), nullable=False),
            sa.Column('drug_name', sa.String(255), nullable=True),
            sa.Column('relationship', sa.String(30), nullable=False),
            sa.Column('condition_mesh_id', sa.String(20), nullable=True),
            sa.Column('condition_name', sa.String(255), nullable=False),
            sa.Column('condition_icd10_mapped', sa.String(10), nullable=True),
            sa.Column('source', sa.String(50), server_default='MED-RT'),
            sa.Column('source_version', sa.Date(), nullable=True),
            sa.Column('ingested_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('idx_vi_rxcui', 'valid_indications', ['rxcui'])
        op.create_index('idx_vi_icd10', 'valid_indications', ['condition_icd10_mapped'])

    # Table 10: guideline_packs
    if not _table_exists('guideline_packs'):
        op.create_table('guideline_packs',
            sa.Column('pack_id', sa.String(50), primary_key=True),
            sa.Column('source_org', sa.String(255), nullable=False),
            sa.Column('title', sa.String(500), nullable=False),
            sa.Column('version_date', sa.Date(), nullable=False),
            sa.Column('doc_sha256', sa.String(64), nullable=False),
            sa.Column('specialty', sa.String(50), nullable=True),
            sa.Column('conditions_covered', ARRAY(sa.String()), nullable=True),
            sa.Column('evidence_grade', sa.String(20), nullable=True),
            sa.Column('language', sa.String(5), server_default='en'),
            sa.Column('is_active', sa.Boolean(), server_default='true'),
            sa.Column('superseded_by', sa.String(50), nullable=True),
            sa.Column('expiry_notification_sent', sa.Boolean(), server_default='false'),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )

    # Table 11: guideline_chunks
    if not _table_exists('guideline_chunks'):
        op.create_table('guideline_chunks',
            sa.Column('chunk_id', sa.String(50), primary_key=True),
            sa.Column('pack_id', sa.String(50), sa.ForeignKey('guideline_packs.pack_id'), nullable=False),
            sa.Column('page_number', sa.Integer(), nullable=True),
            sa.Column('chunk_index', sa.Integer(), nullable=True),
            sa.Column('offset_start', sa.Integer(), nullable=True),
            sa.Column('offset_end', sa.Integer(), nullable=True),
            sa.Column('content_text', sa.Text(), nullable=False),
            sa.Column('content_hash', sa.String(64), nullable=True),
            sa.Column('embedding_model', sa.String(50), nullable=True),
            sa.Column('evidence_tier', sa.Integer(), server_default='1'),
            sa.Column('topics', ARRAY(sa.String()), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('idx_gc_pack', 'guideline_chunks', ['pack_id'])

    # Table 14: condition_phase_rules
    if not _table_exists('condition_phase_rules'):
        op.create_table('condition_phase_rules',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('condition_icd10', sa.String(10), nullable=False),
            sa.Column('condition_name', sa.String(255), nullable=False),
            sa.Column('procedure_code', sa.String(20), nullable=True),
            sa.Column('phase_name', sa.String(30), nullable=False),
            sa.Column('phase_order', sa.Integer(), nullable=False),
            sa.Column('days_from_onset_min', sa.Integer(), nullable=False),
            sa.Column('days_from_onset_max', sa.Integer(), nullable=True),
            sa.Column('entry_criteria', sa.JSON(), nullable=False),
            sa.Column('exit_criteria', sa.JSON(), nullable=False),
            sa.Column('auto_advance', sa.Boolean(), server_default='false'),
            sa.Column('laterality_matters', sa.Boolean(), server_default='false'),
            sa.Column('weight_bearing_status', sa.String(10), nullable=True),
            sa.Column('surgeon_clearance_required', sa.Boolean(), server_default='false'),
            sa.Column('custom_precautions', sa.Text(), nullable=True),
            sa.Column('evidence_source', sa.String(255), nullable=True),
            sa.Column('version', sa.Integer(), server_default='1'),
            sa.Column('is_active', sa.Boolean(), server_default='true'),
            sa.UniqueConstraint('condition_icd10', 'procedure_code', 'phase_name', name='uq_condition_phase'),
        )

    # Table 15: progression_rules
    if not _table_exists('progression_rules'):
        op.create_table('progression_rules',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('condition_icd10', sa.String(10), nullable=False),
            sa.Column('from_phase', sa.String(30), nullable=False),
            sa.Column('to_phase', sa.String(30), nullable=False),
            sa.Column('criteria', sa.JSON(), nullable=False),
            sa.Column('minimum_days_in_phase', sa.Integer(), server_default='7'),
            sa.Column('requires_doctor_approval', sa.Boolean(), server_default='false'),
            sa.Column('regression_criteria', sa.JSON(), nullable=True),
            sa.Column('regression_action', sa.Text(), nullable=True),
            sa.Column('plateau_detection', sa.JSON(), nullable=True),
            sa.Column('plateau_action', sa.Text(), nullable=True),
            sa.Column('evidence_source', sa.String(255), nullable=True),
            sa.Column('version', sa.Integer(), server_default='1'),
            sa.Column('is_active', sa.Boolean(), server_default='true'),
        )

    # Table 16: stop_rules
    if not _table_exists('stop_rules'):
        op.create_table('stop_rules',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('rule_code', sa.String(20), nullable=False, unique=True),
            sa.Column('applies_to_exercise_tags', ARRAY(sa.String()), nullable=True),
            sa.Column('applies_to_conditions', ARRAY(sa.String()), nullable=True),
            sa.Column('severity', sa.String(10), nullable=False),
            sa.Column('trigger_description_en', sa.Text(), nullable=False),
            sa.Column('trigger_description_ru', sa.Text(), nullable=True),
            sa.Column('trigger_description_uz', sa.Text(), nullable=True),
            sa.Column('patient_instruction_en', sa.Text(), nullable=False),
            sa.Column('patient_instruction_ru', sa.Text(), nullable=True),
            sa.Column('patient_instruction_uz', sa.Text(), nullable=True),
            sa.Column('caregiver_instruction_en', sa.Text(), nullable=True),
            sa.Column('caregiver_instruction_ru', sa.Text(), nullable=True),
            sa.Column('caregiver_instruction_uz', sa.Text(), nullable=True),
            sa.Column('emergency_number', sa.String(20), nullable=True),
            sa.Column('auto_notify_doctor', sa.Boolean(), server_default='false'),
            sa.Column('auto_pause_plan', sa.Boolean(), server_default='false'),
            sa.Column('evidence_source', sa.String(255), nullable=True),
            sa.Column('version', sa.Integer(), server_default='1'),
            sa.Column('is_active', sa.Boolean(), server_default='true'),
        )

    # Table 17: education_registry
    if not _table_exists('education_registry'):
        op.create_table('education_registry',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('education_id', sa.String(30), nullable=False, unique=True),
            sa.Column('title_en', sa.String(255), nullable=False),
            sa.Column('title_ru', sa.String(255), nullable=True),
            sa.Column('title_uz', sa.String(255), nullable=True),
            sa.Column('content_en', sa.Text(), nullable=False),
            sa.Column('content_ru', sa.Text(), nullable=True),
            sa.Column('content_uz', sa.Text(), nullable=True),
            sa.Column('category', sa.String(30), nullable=False),
            sa.Column('conditions_icd10', ARRAY(sa.String()), nullable=True),
            sa.Column('phases', ARRAY(sa.String()), nullable=True),
            sa.Column('is_mandatory', sa.Boolean(), server_default='false'),
            sa.Column('cognitive_level', sa.String(10), server_default='STANDARD'),
            sa.Column('evidence_source', sa.String(255), nullable=True),
            sa.Column('evidence_tier', sa.Integer(), server_default='2'),
            sa.Column('version', sa.Integer(), server_default='1'),
            sa.Column('is_active', sa.Boolean(), server_default='true'),
        )

    # Table 18: session_templates
    if not _table_exists('session_templates'):
        op.create_table('session_templates',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('specialty', sa.String(50), nullable=False),
            sa.Column('phase', sa.String(30), nullable=False),
            sa.Column('warmup_minutes', sa.Integer(), nullable=False, server_default='5'),
            sa.Column('main_minutes', sa.Integer(), nullable=False, server_default='20'),
            sa.Column('cooldown_minutes', sa.Integer(), nullable=False, server_default='5'),
            sa.Column('education_minutes', sa.Integer(), nullable=False, server_default='5'),
            sa.Column('max_exercises_in_main', sa.Integer(), server_default='6'),
            sa.Column('rest_between_exercises_sec', sa.Integer(), server_default='60'),
            sa.Column('sessions_per_week_min', sa.Integer(), server_default='3'),
            sa.Column('sessions_per_week_max', sa.Integer(), server_default='5'),
            sa.Column('preferred_time_of_day', sa.String(20), nullable=True),
            sa.Column('notes', sa.Text(), nullable=True),
            sa.Column('version', sa.Integer(), server_default='1'),
            sa.Column('is_active', sa.Boolean(), server_default='true'),
            sa.UniqueConstraint('specialty', 'phase', name='uq_session_template'),
        )

    # Table 19: evidence_ledger (IMMUTABLE)
    if not _table_exists('evidence_ledger'):
        op.create_table('evidence_ledger',
            sa.Column('plan_id', UUID(as_uuid=True), primary_key=True),
            sa.Column('patient_id', sa.Integer(), nullable=False),
            sa.Column('plan_version', sa.Integer(), server_default='1'),
            sa.Column('previous_plan_id', UUID(as_uuid=True), nullable=True),
            sa.Column('generated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('timezone', sa.String(50), server_default='Asia/Tashkent'),
            sa.Column('guideline_pack_ids', ARRAY(sa.String()), nullable=False),
            sa.Column('safety_rules_fired', ARRAY(sa.String()), nullable=False),
            sa.Column('drug_verification', sa.JSON(), nullable=False),
            sa.Column('drug_classes_checked', ARRAY(sa.String()), nullable=True),
            sa.Column('unresolved_drugs', ARRAY(sa.String()), nullable=True),
            sa.Column('us_api_available_drugs', ARRAY(sa.String()), nullable=True),
            sa.Column('non_us_drugs_atc_only', ARRAY(sa.String()), nullable=True),
            sa.Column('exercise_ids_prescribed', ARRAY(sa.String()), nullable=True),
            sa.Column('exercises_removed_by_fortress', ARRAY(sa.String()), nullable=True),
            sa.Column('registry_gaps_detected', ARRAY(sa.String()), nullable=True),
            sa.Column('llm_provider', sa.String(50), nullable=True),
            sa.Column('llm_model_version', sa.String(50), nullable=True),
            sa.Column('llm_prompt_hash', sa.String(64), nullable=True),
            sa.Column('llm_response_hash', sa.String(64), nullable=True),
            sa.Column('llm_tokens_used', sa.Integer(), nullable=True),
            sa.Column('llm_cost_usd', sa.Numeric(6, 4), nullable=True),
            sa.Column('fortress_results', sa.JSON(), nullable=True),
            sa.Column('overall_evidence_tier', sa.Integer(), nullable=True),
            sa.Column('is_fully_compliant', sa.Boolean(), nullable=False),
            sa.Column('requires_doctor_review', sa.Boolean(), server_default='false'),
            sa.Column('doctor_review_reasons', ARRAY(sa.String()), nullable=True),
            sa.Column('plan_hash', sa.String(64), nullable=False),
            sa.Column('ledger_signature', sa.String(128), nullable=False),
            sa.Column('signing_key_version', sa.Integer(), server_default='1'),
            sa.Column('api_sources_used', sa.JSON(), nullable=True),
            sa.Column('system_degradation_flags', ARRAY(sa.String()), nullable=True),
            sa.Column('table_versions_used', sa.JSON(), nullable=True),
            sa.Column('ai_disclosure_shown', sa.Boolean(), server_default='true'),
            sa.Column('patient_consent_id', sa.Integer(), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('idx_el_patient', 'evidence_ledger', ['patient_id'])
        # Immutability trigger
        op.execute("""
            CREATE OR REPLACE FUNCTION prevent_ledger_mutation() RETURNS TRIGGER AS $$
            BEGIN
                RAISE EXCEPTION 'Evidence ledger is IMMUTABLE. Cannot % rows.', TG_OP;
                RETURN NULL;
            END;
            $$ LANGUAGE plpgsql;
        """)
        op.execute("""
            DROP TRIGGER IF EXISTS trg_immutable_ledger ON evidence_ledger;
            CREATE TRIGGER trg_immutable_ledger BEFORE UPDATE OR DELETE ON evidence_ledger
            FOR EACH ROW EXECUTE FUNCTION prevent_ledger_mutation();
        """)

    # Table 20: plan_item_evidence
    if not _table_exists('plan_item_evidence'):
        op.create_table('plan_item_evidence',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('plan_id', UUID(as_uuid=True), sa.ForeignKey('evidence_ledger.plan_id'), nullable=False),
            sa.Column('item_id', UUID(as_uuid=True), nullable=False),
            sa.Column('item_type', sa.String(20), nullable=False),
            sa.Column('exercise_id', sa.String(100), nullable=True),
            sa.Column('laterality', sa.String(15), nullable=True),
            sa.Column('pack_id', sa.String(50), nullable=True),
            sa.Column('chunk_ids', ARRAY(sa.String()), nullable=True),
            sa.Column('evidence_tier', sa.Integer(), nullable=False),
            sa.Column('safety_rules_applied', ARRAY(sa.String()), nullable=True),
            sa.Column('drug_modifications_applied', ARRAY(sa.String()), nullable=True),
            sa.Column('dose_assigned', sa.JSON(), nullable=True),
            sa.Column('dose_envelope_from_registry', sa.JSON(), nullable=True),
            sa.Column('fortress_v2_registry', sa.Boolean(), nullable=True),
            sa.Column('fortress_v3_dose', sa.Boolean(), nullable=True),
            sa.Column('fortress_v4_contra', sa.Boolean(), nullable=True),
            sa.Column('fortress_v5_drug', sa.Boolean(), nullable=True),
            sa.Column('fortress_v7_evidence', sa.Boolean(), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('idx_pie_plan', 'plan_item_evidence', ['plan_id'])

    # Table 21: doctor_signoffs
    if not _table_exists('doctor_signoffs'):
        op.create_table('doctor_signoffs',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('plan_id', UUID(as_uuid=True), sa.ForeignKey('evidence_ledger.plan_id'), nullable=False),
            sa.Column('doctor_user_id', sa.Integer(), nullable=False),
            sa.Column('action', sa.String(30), nullable=False),
            sa.Column('edits_made', sa.JSON(), nullable=True),
            sa.Column('edit_rationale', sa.Text(), nullable=True),
            sa.Column('yellow_flags_reviewed', ARRAY(sa.String()), nullable=True),
            sa.Column('override_rules', ARRAY(sa.String()), nullable=True),
            sa.Column('override_justification', sa.Text(), nullable=True),
            sa.Column('drug_alerts_reviewed', ARRAY(sa.String()), nullable=True),
            sa.Column('drug_alert_actions', sa.JSON(), nullable=True),
            sa.Column('plan_hash_at_signoff', sa.String(64), nullable=False),
            sa.Column('signed_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )

    # Table 22: plan_lineage
    if not _table_exists('plan_lineage'):
        op.create_table('plan_lineage',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('patient_id', sa.Integer(), nullable=False),
            sa.Column('plan_id', UUID(as_uuid=True), sa.ForeignKey('evidence_ledger.plan_id'), nullable=False),
            sa.Column('sequence_number', sa.Integer(), nullable=False),
            sa.Column('phase_at_generation', sa.String(30), nullable=True),
            sa.Column('previous_plan_id', UUID(as_uuid=True), nullable=True),
            sa.Column('reason', sa.String(30), nullable=False),
            sa.Column('improvements_from_previous', sa.JSON(), nullable=True),
            sa.Column('drug_changes_from_previous', sa.JSON(), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.UniqueConstraint('patient_id', 'sequence_number', name='uq_patient_plan_seq'),
        )

    # Table 23: table_changelog
    if not _table_exists('table_changelog'):
        op.create_table('table_changelog',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('table_name', sa.String(50), nullable=False),
            sa.Column('record_id', sa.Integer(), nullable=False),
            sa.Column('field_changed', sa.String(100), nullable=False),
            sa.Column('old_value', sa.Text(), nullable=True),
            sa.Column('new_value', sa.Text(), nullable=True),
            sa.Column('change_reason', sa.Text(), nullable=False),
            sa.Column('changed_by', sa.String(100), nullable=False),
            sa.Column('approved_by', sa.String(100), nullable=True),
            sa.Column('approval_status', sa.String(20), server_default='PENDING'),
            sa.Column('effective_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('changed_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('idx_changelog_table', 'table_changelog', ['table_name', 'record_id'])

    # Table 24: patient_allergies
    if not _table_exists('patient_allergies'):
        op.create_table('patient_allergies',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('patient_id', sa.Integer(), nullable=False),
            sa.Column('allergy_type', sa.String(20), nullable=False),
            sa.Column('allergen', sa.String(100), nullable=False),
            sa.Column('severity', sa.String(20), server_default='MODERATE'),
            sa.Column('reported_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('reported_by', sa.String(100), nullable=True),
        )
        op.create_index('idx_pa_patient', 'patient_allergies', ['patient_id'])

    # Table 25: patient_goals
    if not _table_exists('patient_goals'):
        op.create_table('patient_goals',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('patient_id', sa.Integer(), nullable=False),
            sa.Column('goal_text_en', sa.Text(), nullable=False),
            sa.Column('goal_text_original', sa.Text(), nullable=True),
            sa.Column('goal_type', sa.String(30), nullable=True),
            sa.Column('target_date', sa.Date(), nullable=True),
            sa.Column('functional_benchmark', sa.JSON(), nullable=True),
            sa.Column('is_active', sa.Boolean(), server_default='true'),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('idx_pg_patient', 'patient_goals', ['patient_id'])

    # Table 26: adverse_event_feedback
    if not _table_exists('adverse_event_feedback'):
        op.create_table('adverse_event_feedback',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('patient_id', sa.Integer(), nullable=False),
            sa.Column('plan_id', UUID(as_uuid=True), sa.ForeignKey('evidence_ledger.plan_id'), nullable=True),
            sa.Column('exercise_id', sa.String(100), nullable=True),
            sa.Column('event_type', sa.String(30), nullable=False),
            sa.Column('severity', sa.String(20), nullable=False),
            sa.Column('description', sa.Text(), nullable=True),
            sa.Column('reported_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('doctor_notified', sa.Boolean(), server_default='false'),
            sa.Column('resolution', sa.Text(), nullable=True),
            sa.Column('fed_back_to_registry', sa.Boolean(), server_default='false'),
        )
        op.create_index('idx_aef_exercise', 'adverse_event_feedback', ['exercise_id'])

    # Table 27: registry_gap_tracker
    if not _table_exists('registry_gap_tracker'):
        op.create_table('registry_gap_tracker',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('condition_icd10', sa.String(10), nullable=False),
            sa.Column('phase', sa.String(30), nullable=False),
            sa.Column('specialty', sa.String(50), nullable=True),
            sa.Column('gap_type', sa.String(30), nullable=False),
            sa.Column('detected_count', sa.Integer(), server_default='1'),
            sa.Column('first_detected', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('last_detected', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('assigned_to', sa.String(100), nullable=True),
            sa.Column('status', sa.String(20), server_default='OPEN'),
            sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint('condition_icd10', 'phase', 'gap_type', name='uq_registry_gap'),
        )

    # Table 28: patient_consent_records
    if not _table_exists('patient_consent_records'):
        op.create_table('patient_consent_records',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('patient_id', sa.Integer(), nullable=False),
            sa.Column('consent_type', sa.String(30), nullable=False),
            sa.Column('consent_given', sa.Boolean(), nullable=False),
            sa.Column('consent_text_shown', sa.Text(), nullable=False),
            sa.Column('given_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('revocation_effect', sa.Text(), nullable=True),
        )
        op.create_index('idx_pcr_patient', 'patient_consent_records', ['patient_id'])

    # Table 29: diagnosis_local_aliases
    if not _table_exists('diagnosis_local_aliases'):
        op.create_table('diagnosis_local_aliases',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('local_term', sa.String(255), nullable=False),
            sa.Column('local_term_normalized', sa.String(255), nullable=True),
            sa.Column('icd10_code', sa.String(10), nullable=False),
            sa.Column('icd10_name_en', sa.String(255), nullable=True),
            sa.Column('language', sa.String(5), server_default='ru'),
            sa.Column('is_verified', sa.Boolean(), server_default='false'),
            sa.Column('version', sa.Integer(), server_default='1'),
        )
        op.create_index('idx_diag_alias', 'diagnosis_local_aliases', ['local_term_normalized'])

    # Table 30: active_plan_mutex
    if not _table_exists('active_plan_mutex'):
        op.create_table('active_plan_mutex',
            sa.Column('patient_id', sa.Integer(), primary_key=True),
            sa.Column('active_plan_id', UUID(as_uuid=True), nullable=True),
            sa.Column('generation_lock_until', sa.DateTime(timezone=True), nullable=True),
            sa.Column('locked_by_user_id', sa.Integer(), nullable=True),
            sa.Column('locked_at', sa.DateTime(timezone=True), nullable=True),
        )

    # Table 31: plan_expiration
    if not _table_exists('plan_expiration'):
        op.create_table('plan_expiration',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('plan_id', UUID(as_uuid=True), sa.ForeignKey('evidence_ledger.plan_id'), nullable=False),
            sa.Column('patient_id', sa.Integer(), nullable=False),
            sa.Column('phase_duration_days', sa.Integer(), nullable=False),
            sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
            sa.Column('reminder_sent_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('expired_notification_sent', sa.Boolean(), server_default='false'),
            sa.Column('followup_scheduled', sa.Boolean(), server_default='false'),
        )

    # Table 32: system_health_log
    if not _table_exists('system_health_log'):
        op.create_table('system_health_log',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('event_type', sa.String(30), nullable=False),
            sa.Column('service', sa.String(50), nullable=False),
            sa.Column('severity', sa.String(10), nullable=False),
            sa.Column('details', sa.JSON(), nullable=True),
            sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )

    # Table 33: safe_fallback_library
    if not _table_exists('safe_fallback_library'):
        op.create_table('safe_fallback_library',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('fallback_id', sa.String(20), nullable=False, unique=True),
            sa.Column('name_en', sa.String(255), nullable=False),
            sa.Column('name_ru', sa.String(255), nullable=True),
            sa.Column('name_uz', sa.String(255), nullable=True),
            sa.Column('description_en', sa.Text(), nullable=False),
            sa.Column('description_ru', sa.Text(), nullable=True),
            sa.Column('description_uz', sa.Text(), nullable=True),
            sa.Column('category', sa.String(30), nullable=False),
            sa.Column('applicable_specialties', ARRAY(sa.String()), nullable=True),
            sa.Column('applicable_phases', ARRAY(sa.String()), nullable=True),
            sa.Column('contraindications_icd10', ARRAY(sa.String()), server_default='{}'),
            sa.Column('excluded_tags', ARRAY(sa.String()), server_default='{}'),
            sa.Column('dose_default', sa.JSON(), nullable=False),
            sa.Column('is_supervised', sa.Boolean(), server_default='false'),
            sa.Column('video_id', sa.String(50), nullable=True),
            sa.Column('evidence_source', sa.String(255), nullable=False),
            sa.Column('evidence_tier', sa.Integer(), nullable=False, server_default='1'),
            sa.Column('version', sa.Integer(), server_default='1'),
            sa.Column('is_active', sa.Boolean(), server_default='true'),
        )

    # Table 34: plan_delivery_confirmation
    if not _table_exists('plan_delivery_confirmation'):
        op.create_table('plan_delivery_confirmation',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('plan_id', UUID(as_uuid=True), sa.ForeignKey('evidence_ledger.plan_id'), nullable=False),
            sa.Column('patient_id', sa.Integer(), nullable=False),
            sa.Column('delivered_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('opened_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('read_time_seconds', sa.Integer(), nullable=True),
            sa.Column('acknowledged_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('language_viewed', sa.String(5), nullable=True),
            sa.Column('device_type', sa.String(30), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )

    # Table 35: drug_therapeutic_ranges
    if not _table_exists('drug_therapeutic_ranges'):
        op.create_table('drug_therapeutic_ranges',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('drug_class_code', sa.String(10), nullable=True),
            sa.Column('rxcui', sa.Integer(), nullable=True),
            sa.Column('drug_name', sa.String(255), nullable=False),
            sa.Column('route', sa.String(30), server_default='oral'),
            sa.Column('dose_unit', sa.String(20), nullable=False),
            sa.Column('typical_dose_min', sa.Numeric(10, 2), nullable=True),
            sa.Column('typical_dose_max', sa.Numeric(10, 2), nullable=True),
            sa.Column('max_single_dose', sa.Numeric(10, 2), nullable=True),
            sa.Column('max_daily_dose', sa.Numeric(10, 2), nullable=True),
            sa.Column('frequency_typical', sa.String(30), nullable=True),
            sa.Column('elderly_adjustment', sa.Text(), nullable=True),
            sa.Column('renal_adjustment', sa.Text(), nullable=True),
            sa.Column('source', sa.String(255), nullable=False),
            sa.Column('version', sa.Integer(), server_default='1'),
            sa.Column('is_active', sa.Boolean(), server_default='true'),
        )
        op.create_index('idx_dtr_class', 'drug_therapeutic_ranges', ['drug_class_code'])

    # Table 37: safe_fallback_used_log
    if not _table_exists('safe_fallback_used_log'):
        op.create_table('safe_fallback_used_log',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('plan_id', UUID(as_uuid=True), sa.ForeignKey('evidence_ledger.plan_id'), nullable=False),
            sa.Column('patient_id', sa.Integer(), nullable=False),
            sa.Column('fallback_id', sa.String(20), sa.ForeignKey('safe_fallback_library.fallback_id'), nullable=False),
            sa.Column('reason', sa.String(50), nullable=False),
            sa.Column('condition_icd10', sa.String(10), nullable=True),
            sa.Column('phase', sa.String(30), nullable=True),
            sa.Column('exercises_attempted', sa.Integer(), nullable=True),
            sa.Column('exercises_excluded_by', ARRAY(sa.String()), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index('idx_sflog_reason', 'safe_fallback_used_log', ['reason'])


    # Exercise deactivation protection trigger (Audit Gap #43)
    op.execute("""
        CREATE OR REPLACE FUNCTION check_deactivation() RETURNS TRIGGER AS $$
        BEGIN
            IF NEW.is_active = false AND OLD.is_active = true THEN
                IF EXISTS (SELECT 1 FROM plan_item_evidence pie
                           JOIN evidence_ledger el ON pie.plan_id = el.plan_id
                           WHERE pie.exercise_id = OLD.exercise_id
                           AND el.generated_at > NOW() - INTERVAL '90 days') THEN
                    RAISE EXCEPTION 'Cannot deactivate: exercise in active plans (<90d).';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
    """)
    op.execute("""
        DROP TRIGGER IF EXISTS trg_check_deactivation ON exercise_library;
        CREATE TRIGGER trg_check_deactivation BEFORE UPDATE ON exercise_library
        FOR EACH ROW EXECUTE FUNCTION check_deactivation();
    """)


def downgrade():
    tables = [
        'safe_fallback_used_log', 'drug_therapeutic_ranges', 'plan_delivery_confirmation',
        'safe_fallback_library', 'system_health_log', 'plan_expiration', 'active_plan_mutex',
        'diagnosis_local_aliases', 'patient_consent_records', 'registry_gap_tracker',
        'adverse_event_feedback', 'patient_goals', 'patient_allergies', 'table_changelog',
        'plan_lineage', 'doctor_signoffs', 'plan_item_evidence', 'evidence_ledger',
        'session_templates', 'education_registry', 'stop_rules', 'progression_rules',
        'condition_phase_rules', 'guideline_chunks', 'guideline_packs', 'valid_indications',
        'drug_diagnosis_alerts', 'drug_washout_periods', 'comorbidity_synergy_rules',
        'clinical_safety_modifiers', 'rehab_ddi_pairs', 'drug_specific_overrides',
        'drug_exercise_interactions', 'drug_local_aliases',
    ]
    for t in tables:
        if _table_exists(t):
            op.drop_table(t)
    # Drop immutability trigger function
    op.execute("DROP FUNCTION IF EXISTS prevent_ledger_mutation() CASCADE;")
    op.execute("DROP FUNCTION IF EXISTS check_deactivation() CASCADE;")



