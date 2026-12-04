"""v962: convert clinical Float columns to Numeric for deterministic precision.

Revision ID: v962_qty_float_to_numeric
Revises: v961_mdt_case_conferences
Create Date: 2026-05-11
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "v997_float_to_numeric_clinical_columns"
down_revision = "v996_mdt_case_conferences"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("rehab_progress", "dose_modifier", existing_type=sa.Float(), type_=sa.Numeric(4, 3), postgresql_using="dose_modifier::numeric")
    op.alter_column("rehab_progress", "overall_adherence_percent", existing_type=sa.Float(), type_=sa.Numeric(5, 2), postgresql_using="overall_adherence_percent::numeric")
    op.alter_column("rehab_progress", "avg_pain_last_7_days", existing_type=sa.Float(), type_=sa.Numeric(3, 1), postgresql_using="avg_pain_last_7_days::numeric")
    op.alter_column("rehab_progress", "avg_fatigue_last_7_days", existing_type=sa.Float(), type_=sa.Numeric(3, 1), postgresql_using="avg_fatigue_last_7_days::numeric")
    op.alter_column("daily_log_history", "avg_pain_score", existing_type=sa.Float(), type_=sa.Numeric(3, 1), postgresql_using="avg_pain_score::numeric")
    op.alter_column("daily_log_history", "avg_completion_rate", existing_type=sa.Float(), type_=sa.Numeric(5, 2), postgresql_using="avg_completion_rate::numeric")
    op.alter_column("exercise_session_results", "hold_time_seconds", existing_type=sa.Float(), type_=sa.Numeric(7, 2), postgresql_using="hold_time_seconds::numeric")
    op.alter_column("exercise_session_results", "avg_form_score", existing_type=sa.Float(), type_=sa.Numeric(5, 2), postgresql_using="avg_form_score::numeric")
    op.alter_column("exercise_session_results", "max_rom_achieved", existing_type=sa.Float(), type_=sa.Numeric(5, 2), postgresql_using="max_rom_achieved::numeric")
    op.alter_column("exercise_session_results", "session_duration_seconds", existing_type=sa.Float(), type_=sa.Numeric(7, 2), postgresql_using="session_duration_seconds::numeric")
    op.alter_column("exercise_library", "quality_score", existing_type=sa.Float(), type_=sa.Numeric(5, 2), postgresql_using="quality_score::numeric")
    op.alter_column("patient_analytics_daily", "completion_rate", existing_type=sa.Float(), type_=sa.Numeric(5, 2), postgresql_using="completion_rate::numeric")
    op.alter_column("patient_analytics_daily", "pain_score_avg", existing_type=sa.Float(), type_=sa.Numeric(3, 1), postgresql_using="pain_score_avg::numeric")
    op.alter_column("condition_system_map", "priority", existing_type=sa.Float(), type_=sa.Numeric(8, 4), postgresql_using="priority::numeric")
    op.alter_column("ai_audit_logs", "latency_seconds", existing_type=sa.Float(), type_=sa.Numeric(8, 3), postgresql_using="latency_seconds::numeric")
    op.alter_column("ai_audit_logs", "cost_usd", existing_type=sa.Float(), type_=sa.Numeric(10, 6), postgresql_using="cost_usd::numeric")
    op.alter_column("cme_events", "cpd_credits", existing_type=sa.Float(), type_=sa.Numeric(5, 2), postgresql_using="cpd_credits::numeric")
    op.alter_column("llm_usage_logs", "estimated_cost_usd", existing_type=sa.Float(), type_=sa.Numeric(10, 6), postgresql_using="estimated_cost_usd::numeric")
    op.alter_column("rehab_phases", "max_load_percentage", existing_type=sa.Float(), type_=sa.Numeric(5, 2), postgresql_using="max_load_percentage::numeric")
    op.alter_column("dpi_assessments", "adherence_rate", existing_type=sa.Float(), type_=sa.Numeric(5, 2), postgresql_using="adherence_rate::numeric")
    op.alter_column("universal_assessments", "timed_up_and_go", existing_type=sa.Float(), type_=sa.Numeric(5, 2), postgresql_using="timed_up_and_go::numeric")
    op.alter_column("universal_assessments", "five_times_sit_to_stand", existing_type=sa.Float(), type_=sa.Numeric(5, 2), postgresql_using="five_times_sit_to_stand::numeric")
    op.alter_column("universal_assessments", "ten_meter_walk_time", existing_type=sa.Float(), type_=sa.Numeric(5, 2), postgresql_using="ten_meter_walk_time::numeric")
    op.alter_column("universal_assessments", "ten_meter_walk_speed", existing_type=sa.Float(), type_=sa.Numeric(4, 3), postgresql_using="ten_meter_walk_speed::numeric")


def downgrade() -> None:
    op.alter_column("universal_assessments", "ten_meter_walk_speed", existing_type=sa.Numeric(4, 3), type_=sa.Float(), postgresql_using="ten_meter_walk_speed::double precision")
    op.alter_column("universal_assessments", "ten_meter_walk_time", existing_type=sa.Numeric(5, 2), type_=sa.Float(), postgresql_using="ten_meter_walk_time::double precision")
    op.alter_column("universal_assessments", "five_times_sit_to_stand", existing_type=sa.Numeric(5, 2), type_=sa.Float(), postgresql_using="five_times_sit_to_stand::double precision")
    op.alter_column("universal_assessments", "timed_up_and_go", existing_type=sa.Numeric(5, 2), type_=sa.Float(), postgresql_using="timed_up_and_go::double precision")
    op.alter_column("dpi_assessments", "adherence_rate", existing_type=sa.Numeric(5, 2), type_=sa.Float(), postgresql_using="adherence_rate::double precision")
    op.alter_column("rehab_phases", "max_load_percentage", existing_type=sa.Numeric(5, 2), type_=sa.Float(), postgresql_using="max_load_percentage::double precision")
    op.alter_column("llm_usage_logs", "estimated_cost_usd", existing_type=sa.Numeric(10, 6), type_=sa.Float(), postgresql_using="estimated_cost_usd::double precision")
    op.alter_column("cme_events", "cpd_credits", existing_type=sa.Numeric(5, 2), type_=sa.Float(), postgresql_using="cpd_credits::double precision")
    op.alter_column("ai_audit_logs", "cost_usd", existing_type=sa.Numeric(10, 6), type_=sa.Float(), postgresql_using="cost_usd::double precision")
    op.alter_column("ai_audit_logs", "latency_seconds", existing_type=sa.Numeric(8, 3), type_=sa.Float(), postgresql_using="latency_seconds::double precision")
    op.alter_column("condition_system_map", "priority", existing_type=sa.Numeric(8, 4), type_=sa.Float(), postgresql_using="priority::double precision")
    op.alter_column("patient_analytics_daily", "pain_score_avg", existing_type=sa.Numeric(3, 1), type_=sa.Float(), postgresql_using="pain_score_avg::double precision")
    op.alter_column("patient_analytics_daily", "completion_rate", existing_type=sa.Numeric(5, 2), type_=sa.Float(), postgresql_using="completion_rate::double precision")
    op.alter_column("exercise_library", "quality_score", existing_type=sa.Numeric(5, 2), type_=sa.Float(), postgresql_using="quality_score::double precision")
    op.alter_column("exercise_session_results", "session_duration_seconds", existing_type=sa.Numeric(7, 2), type_=sa.Float(), postgresql_using="session_duration_seconds::double precision")
    op.alter_column("exercise_session_results", "max_rom_achieved", existing_type=sa.Numeric(5, 2), type_=sa.Float(), postgresql_using="max_rom_achieved::double precision")
    op.alter_column("exercise_session_results", "avg_form_score", existing_type=sa.Numeric(5, 2), type_=sa.Float(), postgresql_using="avg_form_score::double precision")
    op.alter_column("exercise_session_results", "hold_time_seconds", existing_type=sa.Numeric(7, 2), type_=sa.Float(), postgresql_using="hold_time_seconds::double precision")
    op.alter_column("daily_log_history", "avg_completion_rate", existing_type=sa.Numeric(5, 2), type_=sa.Float(), postgresql_using="avg_completion_rate::double precision")
    op.alter_column("daily_log_history", "avg_pain_score", existing_type=sa.Numeric(3, 1), type_=sa.Float(), postgresql_using="avg_pain_score::double precision")
    op.alter_column("rehab_progress", "avg_fatigue_last_7_days", existing_type=sa.Numeric(3, 1), type_=sa.Float(), postgresql_using="avg_fatigue_last_7_days::double precision")
    op.alter_column("rehab_progress", "avg_pain_last_7_days", existing_type=sa.Numeric(3, 1), type_=sa.Float(), postgresql_using="avg_pain_last_7_days::double precision")
    op.alter_column("rehab_progress", "overall_adherence_percent", existing_type=sa.Numeric(5, 2), type_=sa.Float(), postgresql_using="overall_adherence_percent::double precision")
    op.alter_column("rehab_progress", "dose_modifier", existing_type=sa.Numeric(4, 3), type_=sa.Float(), postgresql_using="dose_modifier::double precision")
