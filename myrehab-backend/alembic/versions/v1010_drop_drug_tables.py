"""drug-table teardown: drop the 10 hardcoded drug tables (V1)

The deterministic drug oracle and every code surface that read these tables have
been removed; drug-interaction reasoning is now produced entirely by the external
LLM layer (grounded by V4/PMID/NCBI evidence) and is no longer backed by hardcoded
seed tables. This migration drops the now-unused tables.

It is fully reversible: ``downgrade()`` recreates all ten tables with their exact
columns, indexes and constraints (faithful to the models that defined them), so a
downgrade restores the schema (data is not restored — these were seed tables).

Drops (upgrade) / recreates (downgrade), in FK-safe order:
  drug_specific_overrides  (FK -> drug_exercise_interactions)  [dropped first]
  drug_exercise_interactions
  rehab_ddi_pairs
  medication_rules
  drug_local_aliases
  drug_diagnosis_alerts
  drug_therapeutic_ranges
  drug_washout_periods
  food_drug_interactions
  drug_nutrition_rules

Revision ID: v1010_drop_drug_tables
Revises: v1007_cross_clinic_access
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "v1010_drop_drug_tables"
down_revision = "v1007_cross_clinic_access"
branch_labels = None
depends_on = None


# Tables to drop, in an order safe for foreign keys (children before parents).
# drug_specific_overrides has an FK to drug_exercise_interactions, so it goes first.
_DROP_ORDER = [
    "drug_specific_overrides",
    "drug_exercise_interactions",
    "rehab_ddi_pairs",
    "medication_rules",
    "drug_local_aliases",
    "drug_diagnosis_alerts",
    "drug_therapeutic_ranges",
    "drug_washout_periods",
    "food_drug_interactions",
    "drug_nutrition_rules",
]


def _has_table(bind, name: str) -> bool:
    return sa.inspect(bind).has_table(name)


def upgrade() -> None:
    bind = op.get_bind()
    # Idempotent + safe: only drop tables that actually exist on this database.
    for table in _DROP_ORDER:
        if _has_table(bind, table):
            op.drop_table(table)


def downgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"

    def arr(inner):
        # ARRAY(String) on PostgreSQL; degrade to JSON-ish Text elsewhere (SQLite has no ARRAY).
        return postgresql.ARRAY(inner) if is_pg else sa.Text()

    def uuid_pk():
        return postgresql.UUID(as_uuid=True) if is_pg else sa.String(length=36)

    # ---- drug_exercise_interactions (recreated before drug_specific_overrides for the FK) ----
    if not _has_table(bind, "drug_exercise_interactions"):
        op.create_table(
            "drug_exercise_interactions",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("drug_class_code", sa.String(length=10), nullable=False),
            sa.Column("drug_class_name", sa.String(length=100), nullable=False),
            sa.Column("interaction_type", sa.String(length=20), nullable=False),
            sa.Column("modification_rule", sa.Text(), nullable=False),
            sa.Column("excluded_exercise_tags", arr(sa.String()), nullable=False),
            sa.Column("modified_dose_rules", sa.JSON(), nullable=True),
            sa.Column("priority", sa.Integer(), nullable=True),
            sa.Column("evidence_source", sa.String(length=255), nullable=False),
            sa.Column("evidence_tier", sa.Integer(), nullable=False),
            sa.Column("version", sa.Integer(), nullable=True),
            sa.Column("last_reviewed", sa.Date(), nullable=False),
            sa.Column("reviewed_by", sa.String(length=100), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(
            "ix_drug_exercise_interactions_id", "drug_exercise_interactions", ["id"]
        )
        op.create_index(
            "ix_drug_exercise_interactions_drug_class_code",
            "drug_exercise_interactions",
            ["drug_class_code"],
        )

    # ---- drug_specific_overrides (FK -> drug_exercise_interactions.id) ----
    if not _has_table(bind, "drug_specific_overrides"):
        op.create_table(
            "drug_specific_overrides",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("rxcui", sa.Integer(), nullable=True),
            sa.Column("atc_code", sa.String(length=10), nullable=False),
            sa.Column("drug_name", sa.String(length=255), nullable=False),
            sa.Column("override_type", sa.String(length=20), nullable=False),
            sa.Column("override_rule", sa.Text(), nullable=False),
            sa.Column("overrides_class_rule", sa.Integer(), nullable=True),
            sa.Column("priority", sa.Integer(), nullable=True),
            sa.Column("evidence_source", sa.String(length=255), nullable=True),
            sa.Column("version", sa.Integer(), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=True),
            sa.ForeignKeyConstraint(
                ["overrides_class_rule"], ["drug_exercise_interactions.id"]
            ),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_drug_specific_overrides_id", "drug_specific_overrides", ["id"])
        op.create_index(
            "ix_drug_specific_overrides_atc_code", "drug_specific_overrides", ["atc_code"]
        )

    # ---- rehab_ddi_pairs ----
    if not _has_table(bind, "rehab_ddi_pairs"):
        op.create_table(
            "rehab_ddi_pairs",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("drug_class_a", sa.String(length=10), nullable=False),
            sa.Column("drug_class_b", sa.String(length=10), nullable=False),
            sa.Column("rehab_impact", sa.Text(), nullable=False),
            sa.Column("rehab_impact_uz", sa.Text(), nullable=True),
            sa.Column("rehab_impact_ru", sa.Text(), nullable=True),
            sa.Column("severity", sa.String(length=20), nullable=False),
            sa.Column("exercise_implication", sa.Text(), nullable=False),
            sa.Column("modification_action", sa.Text(), nullable=False),
            sa.Column("chain_group", sa.String(length=30), nullable=True),
            sa.Column("evidence_source", sa.String(length=255), nullable=True),
            sa.Column("version", sa.Integer(), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=True),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("drug_class_a", "drug_class_b", name="uq_ddi_pair"),
        )
        op.create_index("ix_rehab_ddi_pairs_id", "rehab_ddi_pairs", ["id"])

    # ---- medication_rules ----
    if not _has_table(bind, "medication_rules"):
        op.create_table(
            "medication_rules",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("drug_name", sa.String(length=100), nullable=False),
            sa.Column("drug_class", sa.String(length=100), nullable=False),
            sa.Column("constraints", sa.JSON(), nullable=False),
            sa.Column("exercise_flags", sa.JSON(), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=True),
            sa.Column("source", sa.String(length=300), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
            ),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_medication_rules_id", "medication_rules", ["id"])
        op.create_index("ix_medication_rules_drug_name", "medication_rules", ["drug_name"])
        op.create_index("ix_medication_rules_drug_class", "medication_rules", ["drug_class"])

    # ---- drug_local_aliases ----
    if not _has_table(bind, "drug_local_aliases"):
        op.create_table(
            "drug_local_aliases",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("local_name", sa.String(length=255), nullable=False),
            sa.Column("local_name_normalized", sa.String(length=255), nullable=False),
            sa.Column("international_ingredient", sa.String(length=255), nullable=False),
            sa.Column("rxcui", sa.Integer(), nullable=True),
            sa.Column("atc_code", sa.String(length=10), nullable=False),
            sa.Column("drug_class", sa.String(length=50), nullable=True),
            sa.Column("country", sa.String(length=5), nullable=True),
            sa.Column("common_doses", arr(sa.String()), nullable=True),
            sa.Column("us_marketed", sa.Boolean(), nullable=True),
            sa.Column("is_verified", sa.Boolean(), nullable=True),
            sa.Column("verified_by", sa.String(length=100), nullable=True),
            sa.Column("version", sa.Integer(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
            ),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_drug_local_aliases_id", "drug_local_aliases", ["id"])
        op.create_index(
            "ix_drug_local_aliases_local_name_normalized",
            "drug_local_aliases",
            ["local_name_normalized"],
        )
        op.create_index("ix_drug_local_aliases_atc_code", "drug_local_aliases", ["atc_code"])

    # ---- drug_diagnosis_alerts ----
    if not _has_table(bind, "drug_diagnosis_alerts"):
        op.create_table(
            "drug_diagnosis_alerts",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("alert_type", sa.String(length=20), nullable=False),
            sa.Column("drug_class_code", sa.String(length=10), nullable=True),
            sa.Column("rxcui", sa.Integer(), nullable=True),
            sa.Column("diagnosis_icd10", sa.String(length=10), nullable=False),
            sa.Column("severity", sa.String(length=10), nullable=False),
            sa.Column("alert_title", sa.Text(), nullable=False),
            sa.Column("alert_title_uz", sa.Text(), nullable=True),
            sa.Column("alert_title_ru", sa.Text(), nullable=True),
            sa.Column("clinical_explanation", sa.Text(), nullable=False),
            sa.Column("patient_risk_factors", sa.Text(), nullable=True),
            sa.Column("rehab_impact", sa.Text(), nullable=False),
            sa.Column("rehab_impact_uz", sa.Text(), nullable=True),
            sa.Column("rehab_impact_ru", sa.Text(), nullable=True),
            sa.Column("evidence_sources", arr(sa.String()), nullable=False),
            sa.Column("alternative_drugs", sa.Text(), nullable=True),
            sa.Column("recommended_action", sa.Text(), nullable=False),
            sa.Column("evidence_tier", sa.Integer(), nullable=True),
            sa.Column("version", sa.Integer(), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=True),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_drug_diagnosis_alerts_id", "drug_diagnosis_alerts", ["id"])
        op.create_index(
            "ix_drug_diagnosis_alerts_alert_type", "drug_diagnosis_alerts", ["alert_type"]
        )
        op.create_index(
            "ix_drug_diagnosis_alerts_drug_class_code",
            "drug_diagnosis_alerts",
            ["drug_class_code"],
        )
        op.create_index(
            "ix_drug_diagnosis_alerts_diagnosis_icd10",
            "drug_diagnosis_alerts",
            ["diagnosis_icd10"],
        )

    # ---- drug_therapeutic_ranges ----
    if not _has_table(bind, "drug_therapeutic_ranges"):
        op.create_table(
            "drug_therapeutic_ranges",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("drug_class_code", sa.String(length=10), nullable=True),
            sa.Column("rxcui", sa.Integer(), nullable=True),
            sa.Column("drug_name", sa.String(length=255), nullable=False),
            sa.Column("route", sa.String(length=30), nullable=True),
            sa.Column("dose_unit", sa.String(length=20), nullable=False),
            sa.Column("typical_dose_min", sa.Numeric(precision=10, scale=2), nullable=True),
            sa.Column("typical_dose_max", sa.Numeric(precision=10, scale=2), nullable=True),
            sa.Column("max_single_dose", sa.Numeric(precision=10, scale=2), nullable=True),
            sa.Column("max_daily_dose", sa.Numeric(precision=10, scale=2), nullable=True),
            sa.Column("frequency_typical", sa.String(length=30), nullable=True),
            sa.Column("elderly_adjustment", sa.Text(), nullable=True),
            sa.Column("renal_adjustment", sa.Text(), nullable=True),
            sa.Column("source", sa.String(length=255), nullable=False),
            sa.Column("version", sa.Integer(), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=True),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_drug_therapeutic_ranges_id", "drug_therapeutic_ranges", ["id"])
        op.create_index(
            "ix_drug_therapeutic_ranges_drug_class_code",
            "drug_therapeutic_ranges",
            ["drug_class_code"],
        )

    # ---- drug_washout_periods ----
    if not _has_table(bind, "drug_washout_periods"):
        op.create_table(
            "drug_washout_periods",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("drug_class_code", sa.String(length=10), nullable=True),
            sa.Column("rxcui", sa.Integer(), nullable=True),
            sa.Column("washout_days", sa.Integer(), nullable=False),
            sa.Column("restrictions_during_washout", sa.Text(), nullable=False),
            sa.Column("excluded_exercise_tags_washout", arr(sa.String()), nullable=True),
            sa.Column("pharmacological_basis", sa.Text(), nullable=True),
            sa.Column("evidence_source", sa.String(length=255), nullable=True),
            sa.Column("version", sa.Integer(), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=True),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_drug_washout_periods_id", "drug_washout_periods", ["id"])
        op.create_index(
            "ix_drug_washout_periods_drug_class_code",
            "drug_washout_periods",
            ["drug_class_code"],
        )

    # ---- food_drug_interactions ----
    if not _has_table(bind, "food_drug_interactions"):
        op.create_table(
            "food_drug_interactions",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("food_id", sa.Integer(), nullable=True),
            sa.Column("food_category", sa.String(length=50), nullable=True),
            sa.Column("food_name_pattern", sa.String(length=200), nullable=True),
            sa.Column("atc_code", sa.String(length=10), nullable=True),
            sa.Column("drug_class", sa.String(length=120), nullable=False),
            sa.Column("interaction_type", sa.String(length=30), nullable=True),
            sa.Column(
                "severity",
                sa.String(length=20),
                server_default="MODERATE",
                nullable=False,
            ),
            sa.Column("mechanism", sa.Text(), nullable=True),
            sa.Column("clinical_guidance_en", sa.Text(), nullable=True),
            sa.Column("clinical_guidance_ru", sa.Text(), nullable=True),
            sa.Column("clinical_guidance_uz", sa.Text(), nullable=True),
            sa.Column("exercise_impact", sa.Text(), nullable=True),
            sa.Column("monitoring_required", sa.Text(), nullable=True),
            sa.Column("evidence_source", sa.String(length=300), nullable=True),
            sa.Column(
                "is_active",
                sa.Boolean(),
                server_default="true",
                nullable=False,
            ),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
            ),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_food_drug_interactions_id", "food_drug_interactions", ["id"])
        op.create_index(
            "ix_food_drug_interactions_food_id", "food_drug_interactions", ["food_id"]
        )
        op.create_index(
            "ix_food_drug_interactions_food_category",
            "food_drug_interactions",
            ["food_category"],
        )
        op.create_index(
            "ix_food_drug_interactions_food_name_pattern",
            "food_drug_interactions",
            ["food_name_pattern"],
        )
        op.create_index(
            "ix_food_drug_interactions_atc_code", "food_drug_interactions", ["atc_code"]
        )
        op.create_index(
            "ix_food_drug_interactions_drug_class", "food_drug_interactions", ["drug_class"]
        )
        op.create_index(
            "ix_food_drug_interactions_severity", "food_drug_interactions", ["severity"]
        )

    # ---- drug_nutrition_rules (UUID PK, composite unique index) ----
    if not _has_table(bind, "drug_nutrition_rules"):
        op.create_table(
            "drug_nutrition_rules",
            sa.Column("id", uuid_pk(), nullable=False),
            sa.Column("atc_code", sa.String(length=10), nullable=False),
            sa.Column("atc_description", sa.String(length=100), nullable=False),
            sa.Column("drug_example", sa.String(length=100), nullable=True),
            sa.Column("nutrient", sa.String(length=100), nullable=False),
            sa.Column("nutrient_category", sa.String(length=50), nullable=True),
            sa.Column("interaction_type", sa.String(length=30), nullable=False),
            sa.Column("severity", sa.String(length=10), nullable=False),
            sa.Column("mechanism", sa.Text(), nullable=False),
            sa.Column("clinical_significance", sa.Text(), nullable=False),
            sa.Column("rehab_relevance", sa.Text(), nullable=True),
            sa.Column("exercise_impact", sa.Text(), nullable=True),
            sa.Column("monitoring_required", sa.Text(), nullable=True),
            sa.Column("dietary_guidance_en", sa.Text(), nullable=False),
            sa.Column("dietary_guidance_ru", sa.Text(), nullable=True),
            sa.Column("dietary_guidance_uz", sa.Text(), nullable=True),
            sa.Column("evidence_source", sa.Text(), nullable=False),
            sa.Column("evidence_level", sa.String(length=1), nullable=True),
            sa.Column("last_reviewed", sa.DateTime(timezone=True), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=True),
            sa.Column("requires_monitoring", sa.Boolean(), nullable=True),
            sa.Column("version", sa.Integer(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_drug_nutrition_rules_atc_code", "drug_nutrition_rules", ["atc_code"])
        op.create_index("ix_drug_nutrition_rules_nutrient", "drug_nutrition_rules", ["nutrient"])
        op.create_index(
            "ix_drug_nutrition_atc_nutrient",
            "drug_nutrition_rules",
            ["atc_code", "nutrient"],
            unique=True,
        )
        op.create_index(
            "ix_drug_nutrition_severity", "drug_nutrition_rules", ["severity"]
        )
