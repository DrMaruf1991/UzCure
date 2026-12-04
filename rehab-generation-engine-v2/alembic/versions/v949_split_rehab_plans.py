"""v949: split rehab_plans (104 cols) into 7 cohesive child tables.

This is the highest-risk migration in the restructure. The original
rehab_plans table mixes 9 concerns (approval, governance, lifecycle,
safety audit, generation meta, baselines, dates, protocol, core).

Strategy:
  1. Create 6 new child tables with FK to rehab_plans(id), ON DELETE CASCADE.
  2. Backfill from existing columns into each child.
  3. KEEP the legacy columns on rehab_plans for now — readers haven't migrated yet.
  4. Future migration v9XX (post-cutover) drops the legacy columns once all
     readers point at the child tables.

This keeps the migration zero-downtime: code paths reading the old columns
keep working until they're explicitly migrated.

Tables created:
  rehab_plan_approvals
  rehab_plan_governance
  rehab_plan_lifecycle
  rehab_plan_safety_audit
  rehab_plan_generation_meta
  rehab_plan_baselines

Revision ID: v949_split_rehab_plans
Revises: v948_drop_dead_tables
Create Date: 2026-05-05
"""
import sqlalchemy as sa
from alembic import op


revision = "v949_split_rehab_plans"
down_revision = "v948_drop_dead_tables"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "rehab_plan_approvals",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "plan_id",
            sa.Integer(),
            sa.ForeignKey("rehab_plans.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
            index=True,
        ),
        sa.Column("is_approved", sa.Boolean(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "approved_by_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("approval_checklist", sa.JSON(), nullable=True),
        sa.Column("delay_approval_threshold_days", sa.Integer(), nullable=True),
        sa.Column("requires_review", sa.Boolean(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "reviewed_by_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
    )
    op.execute(
        """
        INSERT INTO rehab_plan_approvals
            (plan_id, is_approved, approved_at, approved_by_id,
             approval_checklist, delay_approval_threshold_days,
             requires_review, reviewed_at, reviewed_by_id)
        SELECT id, is_approved, approved_at, approved_by_id,
               approval_checklist, delay_approval_threshold_days,
               requires_review, reviewed_at, reviewed_by_id
          FROM rehab_plans
        """
    )

    op.create_table(
        "rehab_plan_governance",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "plan_id",
            sa.Integer(),
            sa.ForeignKey("rehab_plans.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
            index=True,
        ),
        sa.Column("governance_approved_by", sa.String(length=200), nullable=True),
        sa.Column("governance_approval_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("governance_review_due", sa.DateTime(timezone=True), nullable=True),
        sa.Column("governance_safety_alerts", sa.JSON(), nullable=True),
        sa.Column("protocol_template_id", sa.String(length=100), nullable=True),
        sa.Column("protocol_version", sa.String(length=20), nullable=True),
        sa.Column("protocol_status", sa.String(length=20), nullable=True),
    )
    op.execute(
        """
        INSERT INTO rehab_plan_governance
            (plan_id, governance_approved_by, governance_approval_date,
             governance_review_due, governance_safety_alerts,
             protocol_template_id, protocol_version, protocol_status)
        SELECT id, governance_approved_by, governance_approval_date,
               governance_review_due, governance_safety_alerts,
               protocol_template_id, protocol_version, protocol_status
          FROM rehab_plans
        """
    )

    op.create_table(
        "rehab_plan_lifecycle",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "plan_id",
            sa.Integer(),
            sa.ForeignKey("rehab_plans.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
            index=True,
        ),
        sa.Column("planned_start_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("actual_start_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("original_start_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("earliest_start_days", sa.Integer(), nullable=True),
        sa.Column("latest_start_days", sa.Integer(), nullable=True),
        sa.Column("delay_count", sa.Integer(), nullable=True),
        sa.Column("delay_reason", sa.String(length=50), nullable=True),
        sa.Column("delay_notes", sa.Text(), nullable=True),
        sa.Column("auto_alert_sent", sa.Boolean(), nullable=True),
        sa.Column("patient_can_self_delay", sa.Boolean(), nullable=True),
        sa.Column("is_paused", sa.Boolean(), nullable=True),
        sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("pause_reason", sa.String(length=50), nullable=True),
        sa.Column("pause_notes", sa.Text(), nullable=True),
        sa.Column("pause_count", sa.Integer(), nullable=True),
        sa.Column("total_pause_days", sa.Integer(), nullable=True),
        sa.Column("max_pause_days", sa.Integer(), nullable=True),
        sa.Column("ramp_up_enabled", sa.Boolean(), nullable=True),
        sa.Column("ramp_up_days", sa.Integer(), nullable=True),
        sa.Column("schedule_shift_days", sa.Integer(), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("validated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(
        """
        INSERT INTO rehab_plan_lifecycle
            (plan_id, planned_start_date, actual_start_date, original_start_date,
             earliest_start_days, latest_start_days, delay_count, delay_reason,
             delay_notes, auto_alert_sent, patient_can_self_delay,
             is_paused, paused_at, pause_reason, pause_notes, pause_count,
             total_pause_days, max_pause_days, ramp_up_enabled, ramp_up_days,
             schedule_shift_days, delivered_at, validated_at)
        SELECT id, planned_start_date, actual_start_date, original_start_date,
               earliest_start_days, latest_start_days, delay_count, delay_reason,
               delay_notes, auto_alert_sent, patient_can_self_delay,
               is_paused, paused_at, pause_reason, pause_notes, pause_count,
               total_pause_days, max_pause_days, ramp_up_enabled, ramp_up_days,
               schedule_shift_days, delivered_at, validated_at
          FROM rehab_plans
        """
    )

    op.create_table(
        "rehab_plan_safety_audit",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "plan_id",
            sa.Integer(),
            sa.ForeignKey("rehab_plans.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
            index=True,
        ),
        sa.Column("firewall_passed", sa.Boolean(), nullable=True),
        sa.Column("safety_verdict", sa.String(length=20), nullable=True),
        sa.Column("monitoring_validation_status", sa.String(length=30), nullable=True),
        sa.Column("readiness_check_completed", sa.Boolean(), nullable=True),
        sa.Column("readiness_check_passed", sa.Boolean(), nullable=True),
        sa.Column("readiness_check_data", sa.JSON(), nullable=True),
        sa.Column("readiness_check_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("audit_id", sa.String(length=36), nullable=True),
    )
    op.execute(
        """
        INSERT INTO rehab_plan_safety_audit
            (plan_id, firewall_passed, safety_verdict, monitoring_validation_status,
             readiness_check_completed, readiness_check_passed,
             readiness_check_data, readiness_check_at, audit_id)
        SELECT id, firewall_passed, safety_verdict, monitoring_validation_status,
               readiness_check_completed, readiness_check_passed,
               readiness_check_data, readiness_check_at, audit_id
          FROM rehab_plans
        """
    )

    op.create_table(
        "rehab_plan_generation_meta",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "plan_id",
            sa.Integer(),
            sa.ForeignKey("rehab_plans.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
            index=True,
        ),
        sa.Column("engine_version", sa.String(length=20), nullable=True),
        sa.Column("ai_provider", sa.String(length=50), nullable=True),
        sa.Column("ai_confidence_level", sa.String(length=30), nullable=True),
        sa.Column("ai_raw_response", sa.Text(), nullable=True),
        sa.Column("provider_used", sa.String(length=50), nullable=True),
        sa.Column("plan_hash", sa.String(length=64), nullable=True),
        sa.Column("prompt_hash", sa.String(length=64), nullable=True),
        sa.Column("phase_blueprint_key", sa.String(length=64), nullable=True),
        sa.Column("is_fallback", sa.Boolean(), nullable=True),
        sa.Column("render_mode", sa.String(length=30), nullable=True),
        sa.Column("generation_timeout_s", sa.Integer(), nullable=True),
        sa.Column("hallucination_score", sa.Float(), nullable=True),
        sa.Column("hallucination_report", sa.JSON(), nullable=True),
        sa.Column("coverage_score", sa.Float(), nullable=True),
        # `evidence_sources` is TEXT on legacy rehab_plans; keep TEXT for direct copy.
        sa.Column("evidence_sources", sa.Text(), nullable=True),
        sa.Column("guideline_references", sa.JSON(), nullable=True),
        sa.Column("specialty_detected", sa.String(length=50), nullable=True),
        sa.Column("discovery_tier", sa.String(length=30), nullable=True),
    )
    op.execute(
        """
        INSERT INTO rehab_plan_generation_meta
            (plan_id, engine_version, ai_provider, ai_confidence_level,
             ai_raw_response, provider_used, plan_hash, prompt_hash,
             phase_blueprint_key, is_fallback, render_mode, generation_timeout_s,
             hallucination_score, hallucination_report, coverage_score,
             evidence_sources, guideline_references, specialty_detected,
             discovery_tier)
        SELECT id, engine_version, ai_provider, ai_confidence_level,
               ai_raw_response, provider_used, plan_hash, prompt_hash,
               phase_blueprint_key, is_fallback, render_mode, generation_timeout_s,
               hallucination_score, hallucination_report, coverage_score,
               evidence_sources, guideline_references, specialty_detected,
               discovery_tier
          FROM rehab_plans
        """
    )

    op.create_table(
        "rehab_plan_baselines",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "plan_id",
            sa.Integer(),
            sa.ForeignKey("rehab_plans.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
            index=True,
        ),
        # Match legacy rehab_plans column types verbatim for clean SELECT INTO.
        sa.Column("baseline_adl_score", sa.String(length=50), nullable=True),
        sa.Column("baseline_endurance", sa.String(length=50), nullable=True),
        sa.Column("baseline_mobility", sa.String(length=50), nullable=True),
        sa.Column("baseline_pain_score", sa.Integer(), nullable=True),
        sa.Column("weight_bearing_status", sa.String(length=50), nullable=True),
        sa.Column("rom_restrictions", sa.Text(), nullable=True),
        sa.Column("bleeding_risk", sa.Boolean(), nullable=True),
        sa.Column("fall_risk", sa.Boolean(), nullable=True),
        sa.Column("frailty_risk", sa.Boolean(), nullable=True),
        sa.Column("osteoporosis_risk", sa.Boolean(), nullable=True),
        sa.Column("risk_level", sa.String(length=30), nullable=True),
        sa.Column("supervision_level", sa.String(length=30), nullable=True),
        sa.Column("activity_precautions", sa.Text(), nullable=True),
        sa.Column("red_flags", sa.Text(), nullable=True),
        sa.Column("stop_criteria", sa.Text(), nullable=True),
        sa.Column("short_term_goals", sa.Text(), nullable=True),
        sa.Column("long_term_goals", sa.Text(), nullable=True),
        sa.Column("emergency_protocol", sa.Text(), nullable=True),
        sa.Column("clinical_interpretation", sa.Text(), nullable=True),
    )
    op.execute(
        """
        INSERT INTO rehab_plan_baselines
            (plan_id, baseline_adl_score, baseline_endurance, baseline_mobility,
             baseline_pain_score, weight_bearing_status, rom_restrictions,
             bleeding_risk, fall_risk, frailty_risk, osteoporosis_risk,
             risk_level, supervision_level, activity_precautions, red_flags,
             stop_criteria, short_term_goals, long_term_goals,
             emergency_protocol, clinical_interpretation)
        SELECT id, baseline_adl_score, baseline_endurance, baseline_mobility,
               baseline_pain_score, weight_bearing_status, rom_restrictions,
               bleeding_risk, fall_risk, frailty_risk, osteoporosis_risk,
               risk_level, supervision_level, activity_precautions, red_flags,
               stop_criteria, short_term_goals, long_term_goals,
               emergency_protocol, clinical_interpretation
          FROM rehab_plans
        """
    )


def downgrade() -> None:
    for tbl in (
        "rehab_plan_baselines",
        "rehab_plan_generation_meta",
        "rehab_plan_safety_audit",
        "rehab_plan_lifecycle",
        "rehab_plan_governance",
        "rehab_plan_approvals",
    ):
        op.drop_table(tbl)
