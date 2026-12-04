"""v822: Add missing columns for teleconsult_sessions and patient_medications

Fixes production errors:
- teleconsult_sessions.session_code does not exist
- patient_medications.intended_indication does not exist

These columns were defined in v817 guard migration but not applied on production.

Revision ID: v822_fix_missing_columns
Revises: v821_mdt_chat_edit_and_typing
Create Date: 2026-03-31 13:42:00
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = "v822_fix_missing_columns"
down_revision = "v821_mdt_chat_edit_and_typing"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)

    # ── teleconsult_sessions: add all missing columns ──
    if "teleconsult_sessions" in inspector.get_table_names():
        existing = [c["name"] for c in inspector.get_columns("teleconsult_sessions")]
        adds = {
            "session_code": sa.Column("session_code", sa.String(20), nullable=True),
            "title": sa.Column("title", sa.String(200), nullable=True),
            "duration_minutes": sa.Column("duration_minutes", sa.Integer(), nullable=True, server_default="30"),
            "timezone": sa.Column("timezone", sa.String(50), nullable=True, server_default="UTC"),
            "actual_duration_minutes": sa.Column("actual_duration_minutes", sa.Integer(), nullable=True),
            "platform": sa.Column("platform", sa.String(50), nullable=True, server_default="jitsi"),
            "room_url": sa.Column("room_url", sa.String(500), nullable=True),
            "is_recorded": sa.Column("is_recorded", sa.Boolean(), nullable=True, server_default="false"),
            "recording_url": sa.Column("recording_url", sa.String(500), nullable=True),
            "recording_consent": sa.Column("recording_consent", sa.Boolean(), nullable=True, server_default="false"),
            "doctor_notes": sa.Column("doctor_notes", sa.Text(), nullable=True),
            "patient_feedback": sa.Column("patient_feedback", sa.Text(), nullable=True),
            "patient_rating": sa.Column("patient_rating", sa.Integer(), nullable=True),
            "plan_modified": sa.Column("plan_modified", sa.Boolean(), nullable=True, server_default="false"),
            "updated_at": sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        }
        for col_name, col_def in adds.items():
            if col_name not in existing:
                op.add_column("teleconsult_sessions", col_def)

    # ── patient_medications: add all missing columns ──
    if "patient_medications" in inspector.get_table_names():
        existing = [c["name"] for c in inspector.get_columns("patient_medications")]
        adds = {
            "drug_generic_name": sa.Column("drug_generic_name", sa.String(200), nullable=True),
            "intended_indication": sa.Column("intended_indication", sa.String(200), nullable=True),
            "indication_status": sa.Column("indication_status", sa.String(50), nullable=True, server_default="unverified"),
            "guideline_supported": sa.Column("guideline_supported", sa.Boolean(), nullable=True),
            "supporting_guidelines": sa.Column("supporting_guidelines", sa.Text(), nullable=True),
            "evidence_strength": sa.Column("evidence_strength", sa.String(50), nullable=True),
            "affects_exercise_tolerance": sa.Column("affects_exercise_tolerance", sa.Boolean(), nullable=True, server_default="false"),
            "exercise_tolerance_notes": sa.Column("exercise_tolerance_notes", sa.Text(), nullable=True),
            "affects_heart_rate": sa.Column("affects_heart_rate", sa.Boolean(), nullable=True, server_default="false"),
            "affects_blood_pressure": sa.Column("affects_blood_pressure", sa.Boolean(), nullable=True, server_default="false"),
            "cardiovascular_notes": sa.Column("cardiovascular_notes", sa.Text(), nullable=True),
            "affects_balance": sa.Column("affects_balance", sa.Boolean(), nullable=True, server_default="false"),
            "fall_risk_notes": sa.Column("fall_risk_notes", sa.Text(), nullable=True),
            "affects_bleeding_risk": sa.Column("affects_bleeding_risk", sa.Boolean(), nullable=True, server_default="false"),
            "bleeding_risk_notes": sa.Column("bleeding_risk_notes", sa.Text(), nullable=True),
            "affects_healing": sa.Column("affects_healing", sa.Boolean(), nullable=True, server_default="false"),
            "healing_notes": sa.Column("healing_notes", sa.Text(), nullable=True),
            "rehab_risk_level": sa.Column("rehab_risk_level", sa.String(20), nullable=True, server_default="low"),
            "rehab_precautions": sa.Column("rehab_precautions", sa.Text(), nullable=True),
            "monitoring_parameters": sa.Column("monitoring_parameters", sa.Text(), nullable=True),
            "red_flags": sa.Column("red_flags", sa.Text(), nullable=True),
            "patient_explanation": sa.Column("patient_explanation", sa.Text(), nullable=True),
            "patient_watch_for": sa.Column("patient_watch_for", sa.Text(), nullable=True),
            "entered_by": sa.Column("entered_by", sa.Integer(), nullable=True),
        }
        for col_name, col_def in adds.items():
            if col_name not in existing:
                op.add_column("patient_medications", col_def)


def downgrade() -> None:
    # Guard migration — no destructive downgrade
    pass
