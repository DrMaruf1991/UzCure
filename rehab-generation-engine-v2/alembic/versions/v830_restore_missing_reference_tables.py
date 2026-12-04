"""v830: Restore missing reference tables required for plan generation.

Revision ID: v830_ref_tables_restore
Revises: v827_add_missing_indexes_audit
Create Date: 2026-04-10
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = "v830_ref_tables_restore"
down_revision = "v827_add_missing_indexes_audit"
branch_labels = None
depends_on = None


def _has_table(inspector: sa.Inspector, table_name: str) -> bool:
    return table_name in set(inspector.get_table_names())


def _has_index(inspector: sa.Inspector, table_name: str, index_name: str) -> bool:
    try:
        return any(idx.get("name") == index_name for idx in inspector.get_indexes(table_name))
    except Exception:
        return False


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)

    if not _has_table(inspector, "condition_society_map"):
        op.create_table(
            "condition_society_map",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("condition_code", sa.String(length=100), nullable=False),
            sa.Column("society_code", sa.String(length=50), nullable=False),
            sa.Column("is_primary", sa.Boolean(), nullable=True, server_default=sa.text("false")),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("ix_condition_society_map_condition_code", "condition_society_map", ["condition_code"])
        op.create_index("ix_condition_society_map_society_code", "condition_society_map", ["society_code"])

    if not _has_table(inspector, "exercise_conditions"):
        op.create_table(
            "exercise_conditions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("exercise_id", sa.String(length=100), nullable=False),
            sa.Column("condition_code", sa.String(length=100), nullable=False),
            sa.Column("condition_name", sa.String(length=200), nullable=True),
            sa.Column("is_primary", sa.Boolean(), nullable=True, server_default=sa.text("false")),
            sa.Column("evidence_level", sa.String(length=10), nullable=True),
            sa.Column("precautions", sa.Text(), nullable=True),
            sa.Column("contraindicated", sa.Boolean(), nullable=True, server_default=sa.text("false")),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.UniqueConstraint("exercise_id", "condition_code", name="uq_exercise_condition"),
        )
        op.create_index("ix_exercise_conditions_exercise_id", "exercise_conditions", ["exercise_id"])
        op.create_index("ix_exercise_conditions_condition_code", "exercise_conditions", ["condition_code"])

    if not _has_table(inspector, "icd10_keyword_map"):
        op.create_table(
            "icd10_keyword_map",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("keyword", sa.String(length=255), nullable=False, unique=True),
            sa.Column("icd10_code", sa.String(length=10), nullable=False),
            sa.Column("display_en", sa.String(length=255), nullable=True),
            sa.Column("display_ru", sa.String(length=255), nullable=True),
            sa.Column("display_uz", sa.String(length=255), nullable=True),
            sa.Column("language", sa.String(length=5), nullable=True, server_default=sa.text("'en'")),
            sa.Column("is_active", sa.Boolean(), nullable=True, server_default=sa.text("true")),
            sa.Column("source", sa.String(length=50), nullable=True, server_default=sa.text("'seed'")),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("ix_icd10_keyword_map_keyword", "icd10_keyword_map", ["keyword"])
        op.create_index("ix_icd10_keyword_map_icd10_code", "icd10_keyword_map", ["icd10_code"])

    if not _has_table(inspector, "valid_indications"):
        op.create_table(
            "valid_indications",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("rxcui", sa.Integer(), nullable=False),
            sa.Column("drug_name", sa.String(length=255), nullable=True),
            sa.Column("relationship", sa.String(length=30), nullable=False),
            sa.Column("condition_mesh_id", sa.String(length=20), nullable=True),
            sa.Column("condition_name", sa.String(length=255), nullable=False),
            sa.Column("condition_icd10_mapped", sa.String(length=10), nullable=True),
            sa.Column("source", sa.String(length=50), nullable=True, server_default=sa.text("'MED-RT'")),
            sa.Column("source_version", sa.Date(), nullable=True),
            sa.Column("ingested_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("ix_valid_indications_rxcui", "valid_indications", ["rxcui"])
        op.create_index("ix_valid_indications_condition_icd10_mapped", "valid_indications", ["condition_icd10_mapped"])

    if not _has_table(inspector, "table_changelog"):
        op.create_table(
            "table_changelog",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("table_name", sa.String(length=50), nullable=False),
            sa.Column("record_id", sa.Integer(), nullable=False),
            sa.Column("field_changed", sa.String(length=100), nullable=False),
            sa.Column("old_value", sa.Text(), nullable=True),
            sa.Column("new_value", sa.Text(), nullable=True),
            sa.Column("change_reason", sa.Text(), nullable=False),
            sa.Column("changed_by", sa.String(length=100), nullable=False),
            sa.Column("approved_by", sa.String(length=100), nullable=True),
            sa.Column("approval_status", sa.String(length=20), nullable=True, server_default=sa.text("'PENDING'")),
            sa.Column("effective_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("changed_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("ix_table_changelog_table_name", "table_changelog", ["table_name"])

    if not _has_table(inspector, "equity_metrics"):
        op.create_table(
            "equity_metrics",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("date", sa.Date(), nullable=False),
            sa.Column("period_type", sa.String(length=20), nullable=True, server_default=sa.text("'daily'")),
            sa.Column("region_code", sa.String(length=50), nullable=True),
            sa.Column("region_type", sa.String(length=20), nullable=True),
            sa.Column("total_patients", sa.Integer(), nullable=True, server_default=sa.text("0")),
            sa.Column("active_patients", sa.Integer(), nullable=True, server_default=sa.text("0")),
            sa.Column("new_registrations", sa.Integer(), nullable=True, server_default=sa.text("0")),
            sa.Column("rural_patients", sa.Integer(), nullable=True, server_default=sa.text("0")),
            sa.Column("urban_patients", sa.Integer(), nullable=True, server_default=sa.text("0")),
            sa.Column("male_patients", sa.Integer(), nullable=True, server_default=sa.text("0")),
            sa.Column("female_patients", sa.Integer(), nullable=True, server_default=sa.text("0")),
            sa.Column("online_patients", sa.Integer(), nullable=True, server_default=sa.text("0")),
            sa.Column("offline_patients", sa.Integer(), nullable=True, server_default=sa.text("0")),
            sa.Column("uzbek_patients", sa.Integer(), nullable=True, server_default=sa.text("0")),
            sa.Column("russian_patients", sa.Integer(), nullable=True, server_default=sa.text("0")),
            sa.Column("age_18_30", sa.Integer(), nullable=True, server_default=sa.text("0")),
            sa.Column("age_31_50", sa.Integer(), nullable=True, server_default=sa.text("0")),
            sa.Column("age_51_65", sa.Integer(), nullable=True, server_default=sa.text("0")),
            sa.Column("age_65_plus", sa.Integer(), nullable=True, server_default=sa.text("0")),
            sa.Column("plan_completion_rate_rural", sa.Float(), nullable=True),
            sa.Column("plan_completion_rate_urban", sa.Float(), nullable=True),
            sa.Column("plan_completion_rate_male", sa.Float(), nullable=True),
            sa.Column("plan_completion_rate_female", sa.Float(), nullable=True),
            sa.Column("pain_reduction_rural", sa.Float(), nullable=True),
            sa.Column("pain_reduction_urban", sa.Float(), nullable=True),
            sa.Column("tug_improvement_rural", sa.Float(), nullable=True),
            sa.Column("tug_improvement_urban", sa.Float(), nullable=True),
            sa.Column("avg_time_to_first_session_rural", sa.Float(), nullable=True),
            sa.Column("avg_time_to_first_session_urban", sa.Float(), nullable=True),
            sa.Column("dropout_rate_rural", sa.Float(), nullable=True),
            sa.Column("dropout_rate_urban", sa.Float(), nullable=True),
            sa.Column("adverse_events_rural", sa.Integer(), nullable=True, server_default=sa.text("0")),
            sa.Column("adverse_events_urban", sa.Integer(), nullable=True, server_default=sa.text("0")),
            sa.Column("flare_rate_rural", sa.Float(), nullable=True),
            sa.Column("flare_rate_urban", sa.Float(), nullable=True),
            sa.Column("estimated_hospital_days_saved", sa.Integer(), nullable=True, server_default=sa.text("0")),
            sa.Column("estimated_specialist_consults_saved", sa.Integer(), nullable=True, server_default=sa.text("0")),
            sa.Column("cost_per_recovered_patient", sa.Float(), nullable=True),
            sa.Column("detailed_breakdown", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("ix_equity_metrics_date", "equity_metrics", ["date"])
        op.create_index("ix_equity_metrics_region_code", "equity_metrics", ["region_code"])
        op.create_index("ix_equity_metrics_region_type", "equity_metrics", ["region_type"])

    if not _has_table(inspector, "pilot_studies"):
        op.create_table(
            "pilot_studies",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("pilot_id", sa.String(length=100), nullable=False, unique=True),
            sa.Column("name", sa.String(length=255), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("study_type", sa.String(length=50), nullable=True),
            sa.Column("cohorts", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.Column("target_enrollment", sa.Integer(), nullable=True),
            sa.Column("current_enrollment", sa.Integer(), nullable=True, server_default=sa.text("0")),
            sa.Column("start_date", sa.DateTime(timezone=True), nullable=True),
            sa.Column("end_date", sa.DateTime(timezone=True), nullable=True),
            sa.Column("status", sa.String(length=30), nullable=True, server_default=sa.text("'planning'")),
            sa.Column("principal_investigator", sa.String(length=200), nullable=True),
            sa.Column("ethics_approval_id", sa.String(length=100), nullable=True),
            sa.Column("ethics_approval_date", sa.DateTime(timezone=True), nullable=True),
            sa.Column("sponsor", sa.String(length=200), nullable=True),
            sa.Column("protocol_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.Column("inclusion_criteria", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.Column("exclusion_criteria", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.Column("primary_outcomes", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.Column("secondary_outcomes", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.Column("data_collection_strictness", sa.String(length=20), nullable=True, server_default=sa.text("'high'")),
            sa.Column("required_assessments", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("ix_pilot_studies_pilot_id", "pilot_studies", ["pilot_id"], unique=True)
        op.create_index("ix_pilot_studies_status", "pilot_studies", ["status"])

    if not _has_table(inspector, "pilot_study_participants"):
        op.create_table(
            "pilot_study_participants",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("study_id", sa.Integer(), nullable=False),
            sa.Column("patient_id", sa.Integer(), nullable=False),
            sa.Column("enrolled_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("status", sa.String(length=20), nullable=True, server_default=sa.text("'enrolled'")),
            sa.Column("withdrawal_reason", sa.Text(), nullable=True),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(["study_id"], ["pilot_studies.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["patient_id"], ["patients.id"], ondelete="CASCADE"),
            sa.UniqueConstraint("study_id", "patient_id", name="uq_study_patient"),
        )
        op.create_index("ix_pilot_study_participants_study_id", "pilot_study_participants", ["study_id"])
        op.create_index("ix_pilot_study_participants_patient_id", "pilot_study_participants", ["patient_id"])
        op.create_index("ix_pilot_study_participants_status", "pilot_study_participants", ["status"])

    if not _has_table(inspector, "supplement_catalogue"):
        op.create_table(
            "supplement_catalogue",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("canonical_name_en", sa.String(length=200), nullable=False),
            sa.Column("name_ru", sa.String(length=200), nullable=True),
            sa.Column("name_uz", sa.String(length=200), nullable=True),
            sa.Column("local_brand_names", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.Column("aliases", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.Column("interacting_drug_classes", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.Column("interaction_severity", sa.String(length=20), nullable=True),
            sa.Column("interaction_mechanism", sa.Text(), nullable=True),
            sa.Column("clinical_guidance_en", sa.Text(), nullable=True),
            sa.Column("exercise_impact", sa.Text(), nullable=True),
            sa.Column("evidence_source", sa.String(length=500), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("ix_supplement_catalogue_canonical_name_en", "supplement_catalogue", ["canonical_name_en"])
        op.create_index("ix_supplement_catalogue_name_ru", "supplement_catalogue", ["name_ru"])
        op.create_index("ix_supplement_catalogue_name_uz", "supplement_catalogue", ["name_uz"])

    if not _has_table(inspector, "local_foods"):
        op.create_table(
            "local_foods",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("canonical_name_en", sa.String(length=200), nullable=False),
            sa.Column("name_ru", sa.String(length=200), nullable=True),
            sa.Column("name_uz_cyrillic", sa.String(length=200), nullable=True),
            sa.Column("name_uz_latin", sa.String(length=200), nullable=True),
            sa.Column("aliases", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.Column("interacting_drug_classes", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.Column("interaction_severity", sa.String(length=20), nullable=True),
            sa.Column("interaction_mechanism", sa.Text(), nullable=True),
            sa.Column("vitamin_k_mcg", sa.Float(), nullable=True),
            sa.Column("potassium_mg", sa.Float(), nullable=True),
            sa.Column("sodium_mg", sa.Float(), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("ix_local_foods_canonical_name_en", "local_foods", ["canonical_name_en"])
        op.create_index("ix_local_foods_name_ru", "local_foods", ["name_ru"])
        op.create_index("ix_local_foods_name_uz_cyrillic", "local_foods", ["name_uz_cyrillic"])
        op.create_index("ix_local_foods_name_uz_latin", "local_foods", ["name_uz_latin"])

    if not _has_table(inspector, "food_drug_interactions"):
        op.create_table(
            "food_drug_interactions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("food_key", sa.String(length=120), nullable=False),
            sa.Column("drug_class", sa.String(length=120), nullable=False),
            sa.Column("severity", sa.String(length=20), nullable=False, server_default=sa.text("'MODERATE'")),
            sa.Column("mechanism", sa.Text(), nullable=True),
            sa.Column("guidance_en", sa.Text(), nullable=True),
            sa.Column("guidance_ru", sa.Text(), nullable=True),
            sa.Column("guidance_uz", sa.Text(), nullable=True),
            sa.Column("evidence_source", sa.String(length=500), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("ix_food_drug_interactions_food_key", "food_drug_interactions", ["food_key"])
        op.create_index("ix_food_drug_interactions_drug_class", "food_drug_interactions", ["drug_class"])
        op.create_index("ix_food_drug_interactions_severity", "food_drug_interactions", ["severity"])

    inspector = sa.inspect(conn)
    if _has_table(inspector, "condition_system_maps") and not _has_table(inspector, "condition_system_map"):
        op.execute("ALTER TABLE condition_system_maps RENAME TO condition_system_map")

    inspector = sa.inspect(conn)
    if _has_table(inspector, "drug_exercise_interaction_rules") and not _has_table(inspector, "drug_exercise_interactions"):
        op.execute("ALTER TABLE drug_exercise_interaction_rules RENAME TO drug_exercise_interactions")

def downgrade() -> None:
    for table_name in [
        "food_drug_interactions",
        "local_foods",
        "supplement_catalogue",
        "pilot_study_participants",
        "pilot_studies",
        "equity_metrics",
        "table_changelog",
        "valid_indications",
        "icd10_keyword_map",
        "exercise_conditions",
        "condition_society_map",
    ]:
        op.execute(f"DROP TABLE IF EXISTS {table_name} CASCADE")
