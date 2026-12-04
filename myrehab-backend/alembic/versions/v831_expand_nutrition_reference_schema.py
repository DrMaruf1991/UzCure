"""v831: Expand nutrition reference tables to match source seed schema.

Revision ID: v831_expand_nutrition_refs
Revises: v830_ref_tables_restore
Create Date: 2026-04-10
"""

from alembic import op
import sqlalchemy as sa


revision = "v831_expand_nutrition_refs"
down_revision = "v830_ref_tables_restore"
branch_labels = None
depends_on = None


def _ensure_column(table: str, column: sa.Column) -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if table not in inspector.get_table_names():
        return
    existing = {c["name"] for c in inspector.get_columns(table)}
    if column.name not in existing:
        op.add_column(table, column)


def upgrade() -> None:
    # supplement_catalogue
    _ensure_column("supplement_catalogue", sa.Column("supplement_type", sa.String(length=50), nullable=True))
    _ensure_column("supplement_catalogue", sa.Column("active_compound", sa.String(length=200), nullable=True))
    _ensure_column("supplement_catalogue", sa.Column("clinical_guidance_ru", sa.Text(), nullable=True))
    _ensure_column("supplement_catalogue", sa.Column("rehab_indication", sa.Text(), nullable=True))
    _ensure_column("supplement_catalogue", sa.Column("rehab_contraindication", sa.Text(), nullable=True))
    _ensure_column("supplement_catalogue", sa.Column("evidence_level", sa.String(length=5), nullable=True))
    _ensure_column("supplement_catalogue", sa.Column("is_common_in_cis", sa.Boolean(), nullable=True))
    _ensure_column("supplement_catalogue", sa.Column("is_verified", sa.Boolean(), nullable=True))

    # local_foods
    _ensure_column("local_foods", sa.Column("food_category", sa.String(length=50), nullable=True))
    _ensure_column("local_foods", sa.Column("calories_kcal", sa.Float(), nullable=True))
    _ensure_column("local_foods", sa.Column("protein_g", sa.Float(), nullable=True))
    _ensure_column("local_foods", sa.Column("carbs_g", sa.Float(), nullable=True))
    _ensure_column("local_foods", sa.Column("fat_g", sa.Float(), nullable=True))
    _ensure_column("local_foods", sa.Column("fiber_g", sa.Float(), nullable=True))
    _ensure_column("local_foods", sa.Column("phosphorus_mg", sa.Float(), nullable=True))
    _ensure_column("local_foods", sa.Column("glycemic_index", sa.Integer(), nullable=True))
    _ensure_column("local_foods", sa.Column("high_sodium", sa.Boolean(), nullable=True))
    _ensure_column("local_foods", sa.Column("high_potassium", sa.Boolean(), nullable=True))
    _ensure_column("local_foods", sa.Column("high_phosphorus", sa.Boolean(), nullable=True))
    _ensure_column("local_foods", sa.Column("high_vitamin_k", sa.Boolean(), nullable=True))
    _ensure_column("local_foods", sa.Column("high_glycemic", sa.Boolean(), nullable=True))
    _ensure_column("local_foods", sa.Column("high_tyramine", sa.Boolean(), nullable=True))
    _ensure_column("local_foods", sa.Column("contains_grapefruit", sa.Boolean(), nullable=True))
    _ensure_column("local_foods", sa.Column("region", sa.String(length=50), nullable=True))
    _ensure_column("local_foods", sa.Column("is_common_in_region", sa.Boolean(), nullable=True))
    _ensure_column("local_foods", sa.Column("typical_serving_g", sa.Float(), nullable=True))
    _ensure_column("local_foods", sa.Column("is_verified", sa.Boolean(), nullable=True))
    _ensure_column("local_foods", sa.Column("verified_by", sa.String(length=100), nullable=True))
    _ensure_column("local_foods", sa.Column("evidence_source", sa.String(length=300), nullable=True))

    # food_drug_interactions
    _ensure_column("food_drug_interactions", sa.Column("food_id", sa.Integer(), nullable=True))
    _ensure_column("food_drug_interactions", sa.Column("food_category", sa.String(length=50), nullable=True))
    _ensure_column("food_drug_interactions", sa.Column("food_name_pattern", sa.String(length=200), nullable=True))
    _ensure_column("food_drug_interactions", sa.Column("atc_code", sa.String(length=10), nullable=True))
    _ensure_column("food_drug_interactions", sa.Column("interaction_type", sa.String(length=30), nullable=True))
    _ensure_column("food_drug_interactions", sa.Column("clinical_guidance_en", sa.Text(), nullable=True))
    _ensure_column("food_drug_interactions", sa.Column("clinical_guidance_ru", sa.Text(), nullable=True))
    _ensure_column("food_drug_interactions", sa.Column("clinical_guidance_uz", sa.Text(), nullable=True))
    _ensure_column("food_drug_interactions", sa.Column("exercise_impact", sa.Text(), nullable=True))
    _ensure_column("food_drug_interactions", sa.Column("monitoring_required", sa.Text(), nullable=True))
    _ensure_column("food_drug_interactions", sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()))

    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if "food_drug_interactions" in inspector.get_table_names():
        idx = {i["name"] for i in inspector.get_indexes("food_drug_interactions")}
        if "ix_food_drug_interactions_food_category" not in idx:
            op.create_index("ix_food_drug_interactions_food_category", "food_drug_interactions", ["food_category"])
        if "ix_food_drug_interactions_food_name_pattern" not in idx:
            op.create_index("ix_food_drug_interactions_food_name_pattern", "food_drug_interactions", ["food_name_pattern"])
        if "ix_food_drug_interactions_atc_code" not in idx:
            op.create_index("ix_food_drug_interactions_atc_code", "food_drug_interactions", ["atc_code"])


def downgrade() -> None:
    # No destructive downgrade: these columns may already carry production data.
    pass

