"""v825: Add missing tables and plan_exercises columns

Creates 10 missing configuration/lookup tables and adds 3 missing
safety-threshold columns to plan_exercises.

All operations use IF NOT EXISTS guards for idempotency.

Revision ID: v825_missing_tables_and_columns
Revises: v824_sms_jobs_outbox
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSON

revision = "v825_missing_tables_and_columns"
down_revision = "v824_sms_jobs_outbox"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── 1. plan_exercises: 3 missing safety columns ─────────────────────────
    conn = op.get_bind()
    inspector = sa.inspect(conn)

    if "plan_exercises" in inspector.get_table_names():
        existing = {c["name"] for c in inspector.get_columns("plan_exercises")}

        if "stop_if_pain_exceeds" not in existing:
            op.add_column(
                "plan_exercises",
                sa.Column("stop_if_pain_exceeds", sa.Integer(), server_default="7"),
            )

        if "precautions" not in existing:
            op.add_column(
                "plan_exercises",
                sa.Column("precautions", sa.Text(), nullable=True),
            )

        if "contraindications" not in existing:
            op.add_column(
                "plan_exercises",
                sa.Column("contraindications", sa.Text(), nullable=True),
            )

    # ── 2. advisory_templates ───────────────────────────────────────────────
    if "advisory_templates" not in inspector.get_table_names():
        op.create_table(
            "advisory_templates",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("advisory_type", sa.String(50), nullable=False, index=True),
            sa.Column("condition_pattern", JSON, nullable=True),
            sa.Column("template_en", sa.String(2000), nullable=False),
            sa.Column("template_ru", sa.String(2000), nullable=False),
            sa.Column("template_uz", sa.String(2000), nullable=False),
            sa.Column("specialist_type", sa.String(100), nullable=True),
            sa.Column("assessments", JSON, nullable=True),
            sa.Column("reassessment_criteria_en", sa.String(1000), nullable=True),
            sa.Column("reassessment_criteria_ru", sa.String(1000), nullable=True),
            sa.Column("reassessment_criteria_uz", sa.String(1000), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )

    # ── 3. comorbidity_priorities ───────────────────────────────────────────
    if "comorbidity_priorities" not in inspector.get_table_names():
        op.create_table(
            "comorbidity_priorities",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("condition_category", sa.String(50), nullable=False, unique=True, index=True),
            sa.Column("priority_weight", sa.Integer(), nullable=False, server_default="5"),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )

    # ── 4. condition_data_rules ─────────────────────────────────────────────
    if "condition_data_rules" not in inspector.get_table_names():
        op.create_table(
            "condition_data_rules",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("condition_key", sa.String(50), nullable=False, index=True),
            sa.Column("field_path", sa.String(100), nullable=False),
            sa.Column("display_name", sa.String(100), nullable=False),
            sa.Column("priority", sa.String(20), nullable=False, server_default="IMPORTANT"),
            sa.Column("clinical_rationale", sa.String(500), nullable=False),
            sa.Column("doctor_action_en", sa.String(300), nullable=False),
            sa.Column("doctor_action_ru", sa.String(300), nullable=False),
            sa.Column("doctor_action_uz", sa.String(300), nullable=False),
            sa.Column("guideline_source", sa.String(200), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )

    # ── 5. diet_rules ──────────────────────────────────────────────────────
    if "diet_rules" not in inspector.get_table_names():
        op.create_table(
            "diet_rules",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("condition_key", sa.String(50), nullable=False, unique=True, index=True),
            sa.Column("diet_type_en", sa.String(200), nullable=False),
            sa.Column("diet_type_ru", sa.String(200), nullable=False),
            sa.Column("diet_type_uz", sa.String(200), nullable=False),
            sa.Column("caloric_target_en", sa.String(200), nullable=False),
            sa.Column("caloric_target_ru", sa.String(200), nullable=False),
            sa.Column("caloric_target_uz", sa.String(200), nullable=False),
            sa.Column("key_principles_en", JSON, nullable=False, server_default="[]"),
            sa.Column("key_principles_ru", JSON, nullable=False, server_default="[]"),
            sa.Column("key_principles_uz", JSON, nullable=False, server_default="[]"),
            sa.Column("restrictions_en", JSON, nullable=False, server_default="[]"),
            sa.Column("restrictions_ru", JSON, nullable=False, server_default="[]"),
            sa.Column("restrictions_uz", JSON, nullable=False, server_default="[]"),
            sa.Column("hydration", sa.String(200), nullable=True),
            sa.Column("evidence", sa.String(500), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )

    # ── 6. generation_configs ──────────────────────────────────────────────
    if "generation_configs" not in inspector.get_table_names():
        op.create_table(
            "generation_configs",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("specialty", sa.String(50), nullable=False, unique=True, index=True),
            sa.Column("temperature", sa.Float(), nullable=False, server_default="0.4"),
            sa.Column("max_tokens", sa.Integer(), nullable=False, server_default="8192"),
            sa.Column("require_evidence", sa.Boolean(), nullable=False, server_default="true"),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )

    # ── 7. guideline_versions ──────────────────────────────────────────────
    if "guideline_versions" not in inspector.get_table_names():
        op.create_table(
            "guideline_versions",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("guideline_id", sa.String(50), nullable=False, unique=True, index=True),
            sa.Column("society", sa.String(200), nullable=False),
            sa.Column("seed_version", sa.String(50), nullable=True),
            sa.Column("prompt_version", sa.String(50), nullable=True),
            sa.Column("full_citation", sa.String(1000), nullable=False),
            sa.Column("pmid", sa.String(20), nullable=True),
            sa.Column("doi", sa.String(100), nullable=True),
            sa.Column("last_verified", sa.Date(), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )

    # ── 8. non_rehab_icd_patterns ──────────────────────────────────────────
    if "non_rehab_icd_patterns" not in inspector.get_table_names():
        op.create_table(
            "non_rehab_icd_patterns",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("icd_prefix", sa.String(10), nullable=False, unique=True, index=True),
            sa.Column("exclusion_keywords", JSON, nullable=True),
            sa.Column("reason_en", sa.String(500), nullable=False),
            sa.Column("reason_ru", sa.String(500), nullable=False),
            sa.Column("reason_uz", sa.String(500), nullable=False),
            sa.Column("guidance_en", sa.String(500), nullable=False),
            sa.Column("guidance_ru", sa.String(500), nullable=False),
            sa.Column("guidance_uz", sa.String(500), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )

    # ── 9. routing_trigger_rules ───────────────────────────────────────────
    if "routing_trigger_rules" not in inspector.get_table_names():
        op.create_table(
            "routing_trigger_rules",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("verdict", sa.String(30), nullable=False, index=True),
            sa.Column("keyword_patterns", JSON, nullable=False, server_default="[]"),
            sa.Column("required_documentation", JSON, nullable=True),
            sa.Column("reason_en", sa.String(500), nullable=False),
            sa.Column("reason_ru", sa.String(500), nullable=False),
            sa.Column("reason_uz", sa.String(500), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )

    # ── 10. safe_fallback_shells ───────────────────────────────────────────
    if "safe_fallback_shells" not in inspector.get_table_names():
        op.create_table(
            "safe_fallback_shells",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("specialty", sa.String(50), nullable=False, unique=True, index=True),
            sa.Column("short_term_goals_en", JSON, nullable=False, server_default="[]"),
            sa.Column("short_term_goals_ru", JSON, nullable=False, server_default="[]"),
            sa.Column("short_term_goals_uz", JSON, nullable=False, server_default="[]"),
            sa.Column("long_term_goals_en", JSON, nullable=False, server_default="[]"),
            sa.Column("long_term_goals_ru", JSON, nullable=False, server_default="[]"),
            sa.Column("long_term_goals_uz", JSON, nullable=False, server_default="[]"),
            sa.Column("phase_focus_en", sa.String(500), nullable=False),
            sa.Column("phase_focus_ru", sa.String(500), nullable=False),
            sa.Column("phase_focus_uz", sa.String(500), nullable=False),
            sa.Column("precautions_en", sa.String(1000), nullable=False),
            sa.Column("precautions_ru", sa.String(1000), nullable=False),
            sa.Column("precautions_uz", sa.String(1000), nullable=False),
            sa.Column("red_flags_en", JSON, nullable=False, server_default="[]"),
            sa.Column("red_flags_ru", JSON, nullable=False, server_default="[]"),
            sa.Column("red_flags_uz", JSON, nullable=False, server_default="[]"),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )

    # ── 11. supplement_rules ───────────────────────────────────────────────
    if "supplement_rules" not in inspector.get_table_names():
        op.create_table(
            "supplement_rules",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("condition_key", sa.String(50), nullable=False, unique=True, index=True),
            sa.Column("supplements", JSON, nullable=False, server_default="[]"),
            sa.Column("disclaimer_en", sa.String(500), nullable=False,
                      server_default="Consult physician before starting any supplementation."),
            sa.Column("disclaimer_ru", sa.String(500), nullable=False,
                      server_default="Проконсультируйтесь с врачом перед приёмом добавок."),
            sa.Column("disclaimer_uz", sa.String(500), nullable=False,
                      server_default="Qo'shimchalarni qabul qilishdan oldin shifokor bilan maslahatlashing."),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )


def downgrade() -> None:
    # Drop tables in reverse order
    for table in [
        "supplement_rules",
        "safe_fallback_shells",
        "routing_trigger_rules",
        "non_rehab_icd_patterns",
        "guideline_versions",
        "generation_configs",
        "diet_rules",
        "condition_data_rules",
        "comorbidity_priorities",
        "advisory_templates",
    ]:
        op.drop_table(table)

    # Drop plan_exercises columns
    op.drop_column("plan_exercises", "contraindications")
    op.drop_column("plan_exercises", "precautions")
    op.drop_column("plan_exercises", "stop_if_pain_exceeds")
