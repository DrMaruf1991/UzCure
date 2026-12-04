"""v800: Complete audit fixes — 10 new tables, 7 orphan drops

Revision ID: v800_complete_audit_fixes
Revises: v711_add_video_status
Create Date: 2026-03-16
"""
from alembic import op
import sqlalchemy as sa

revision = "v800_complete_audit_fixes"
down_revision = "v711_add_video_status"
branch_labels = None
depends_on = None


def upgrade() -> None:
    new_tables = {
        "non_rehab_icd_patterns": [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("icd_prefix", sa.String(10), nullable=False, unique=True),
            sa.Column("exclusion_keywords", sa.JSON(), nullable=True),
            sa.Column("reason_en", sa.String(500), nullable=False),
            sa.Column("reason_ru", sa.String(500), nullable=False),
            sa.Column("reason_uz", sa.String(500), nullable=False),
            sa.Column("guidance_en", sa.String(500), nullable=False),
            sa.Column("guidance_ru", sa.String(500), nullable=False),
            sa.Column("guidance_uz", sa.String(500), nullable=False),
            sa.Column("is_active", sa.Boolean(), default=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        ],
        "routing_trigger_rules": [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("verdict", sa.String(30), nullable=False),
            sa.Column("keyword_patterns", sa.JSON(), nullable=False),
            sa.Column("required_documentation", sa.JSON(), nullable=True),
            sa.Column("reason_en", sa.String(500), nullable=False),
            sa.Column("reason_ru", sa.String(500), nullable=False),
            sa.Column("reason_uz", sa.String(500), nullable=False),
            sa.Column("is_active", sa.Boolean(), default=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        ],
        "safe_fallback_shells": [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("specialty", sa.String(50), nullable=False, unique=True),
            sa.Column("short_term_goals_en", sa.JSON()),
            sa.Column("short_term_goals_ru", sa.JSON()),
            sa.Column("short_term_goals_uz", sa.JSON()),
            sa.Column("long_term_goals_en", sa.JSON()),
            sa.Column("long_term_goals_ru", sa.JSON()),
            sa.Column("long_term_goals_uz", sa.JSON()),
            sa.Column("phase_focus_en", sa.String(500)),
            sa.Column("phase_focus_ru", sa.String(500)),
            sa.Column("phase_focus_uz", sa.String(500)),
            sa.Column("precautions_en", sa.String(1000)),
            sa.Column("precautions_ru", sa.String(1000)),
            sa.Column("precautions_uz", sa.String(1000)),
            sa.Column("red_flags_en", sa.JSON()),
            sa.Column("red_flags_ru", sa.JSON()),
            sa.Column("red_flags_uz", sa.JSON()),
            sa.Column("is_active", sa.Boolean(), default=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        ],
        "advisory_templates": [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("advisory_type", sa.String(50), nullable=False),
            sa.Column("condition_pattern", sa.JSON()),
            sa.Column("template_en", sa.String(2000)),
            sa.Column("template_ru", sa.String(2000)),
            sa.Column("template_uz", sa.String(2000)),
            sa.Column("specialist_type", sa.String(100)),
            sa.Column("assessments", sa.JSON()),
            sa.Column("reassessment_criteria_en", sa.String(1000)),
            sa.Column("reassessment_criteria_ru", sa.String(1000)),
            sa.Column("reassessment_criteria_uz", sa.String(1000)),
            sa.Column("is_active", sa.Boolean(), default=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        ],
        "condition_data_rules": [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("condition_key", sa.String(50), nullable=False),
            sa.Column("field_path", sa.String(100), nullable=False),
            sa.Column("display_name", sa.String(100)),
            sa.Column("priority", sa.String(20), default="IMPORTANT"),
            sa.Column("clinical_rationale", sa.String(500)),
            sa.Column("doctor_action_en", sa.String(300)),
            sa.Column("doctor_action_ru", sa.String(300)),
            sa.Column("doctor_action_uz", sa.String(300)),
            sa.Column("guideline_source", sa.String(200)),
            sa.Column("is_active", sa.Boolean(), default=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        ],
        "guideline_versions": [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("guideline_id", sa.String(50), nullable=False, unique=True),
            sa.Column("society", sa.String(200)),
            sa.Column("seed_version", sa.String(50)),
            sa.Column("prompt_version", sa.String(50)),
            sa.Column("full_citation", sa.String(1000)),
            sa.Column("pmid", sa.String(20)),
            sa.Column("doi", sa.String(100)),
            sa.Column("last_verified", sa.Date()),
            sa.Column("is_active", sa.Boolean(), default=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        ],
        "diet_rules": [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("condition_key", sa.String(50), nullable=False, unique=True),
            sa.Column("diet_type_en", sa.String(200)),
            sa.Column("diet_type_ru", sa.String(200)),
            sa.Column("diet_type_uz", sa.String(200)),
            sa.Column("caloric_target_en", sa.String(200)),
            sa.Column("caloric_target_ru", sa.String(200)),
            sa.Column("caloric_target_uz", sa.String(200)),
            sa.Column("key_principles_en", sa.JSON()),
            sa.Column("key_principles_ru", sa.JSON()),
            sa.Column("key_principles_uz", sa.JSON()),
            sa.Column("restrictions_en", sa.JSON()),
            sa.Column("restrictions_ru", sa.JSON()),
            sa.Column("restrictions_uz", sa.JSON()),
            sa.Column("hydration", sa.String(200)),
            sa.Column("evidence", sa.String(500)),
            sa.Column("is_active", sa.Boolean(), default=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        ],
        "supplement_rules": [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("condition_key", sa.String(50), nullable=False, unique=True),
            sa.Column("supplements", sa.JSON()),
            sa.Column("disclaimer_en", sa.String(500)),
            sa.Column("disclaimer_ru", sa.String(500)),
            sa.Column("disclaimer_uz", sa.String(500)),
            sa.Column("is_active", sa.Boolean(), default=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        ],
        "generation_configs": [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("specialty", sa.String(50), nullable=False, unique=True),
            sa.Column("temperature", sa.Float(), default=0.4),
            sa.Column("max_tokens", sa.Integer(), default=8192),
            sa.Column("require_evidence", sa.Boolean(), default=True),
            sa.Column("is_active", sa.Boolean(), default=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        ],
        "comorbidity_priorities": [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("condition_category", sa.String(50), nullable=False, unique=True),
            sa.Column("priority_weight", sa.Integer(), default=5),
            sa.Column("is_active", sa.Boolean(), default=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        ],
    }

    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    for table_name, columns in new_tables.items():
        if table_name not in existing_tables:
            op.create_table(table_name, *columns)

    orphans = [
        "condition_society_map", "equity_metrics",
        "exercise_conditions", "icd10_keyword_map",
        "pilot_studies", "pilot_study_participants",
        "table_changelog", "valid_indications",
    ]
    for orphan in orphans:
        if orphan in existing_tables:
            op.execute(f"DROP TABLE {orphan} CASCADE")


def downgrade() -> None:
    new_table_names = [
        "non_rehab_icd_patterns", "routing_trigger_rules", "safe_fallback_shells",
        "advisory_templates", "condition_data_rules", "guideline_versions",
        "diet_rules", "supplement_rules", "generation_configs", "comorbidity_priorities",
    ]
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing = set(inspector.get_table_names())
    for t in new_table_names:
        if t in existing:
            op.drop_table(t)