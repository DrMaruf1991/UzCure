"""v827: Add missing indexes on ForeignKey columns and composite indexes.

DB-001 Database Index Audit — P0 performance fix.
Adds index=True to ~48 ForeignKey columns that were missing indexes,
plus composite indexes for frequent query patterns.

All indexes are created with IF NOT EXISTS safety (PostgreSQL 9.5+).
Downgrade drops only the indexes this migration created.

Revision ID: v827_add_missing_indexes_audit
Revises: v826_sms_security_hardening
Create Date: 2026-04-08 10:00:00
"""

from alembic import op

revision = "v827_add_missing_indexes_audit"
down_revision = "v826_sms_security_hardening"
branch_labels = None
depends_on = None


# ── helper ──────────────────────────────────────────────────────────────────
def _safe_create_index(index_name: str, table: str, columns: list, unique: bool = False) -> None:
    """Create index only if it does not already exist (idempotent)."""
    unique_str = "UNIQUE " if unique else ""
    cols = ", ".join(columns)
    op.execute(
        f"CREATE {unique_str}INDEX IF NOT EXISTS {index_name} ON {table} ({cols})"
    )


def _safe_drop_index(index_name: str) -> None:
    """Drop index only if it exists (idempotent)."""
    op.execute(f"DROP INDEX IF EXISTS {index_name}")


# ── upgrade ─────────────────────────────────────────────────────────────────
def upgrade() -> None:
    # ================================================================
    # GROUP 1: Core clinical tables (highest query volume)
    # ================================================================

    # daily_logs — patient_id, log_date, alert_acknowledged_by
    _safe_create_index("ix_daily_logs_patient_id", "daily_logs", ["patient_id"])
    _safe_create_index("ix_daily_logs_log_date", "daily_logs", ["log_date"])
    _safe_create_index("ix_daily_logs_alert_acknowledged_by", "daily_logs", ["alert_acknowledged_by"])
    # Composite: patient + date (most common query pattern for daily check-ins)
    _safe_create_index("ix_daily_logs_patient_date", "daily_logs", ["patient_id", "log_date"])

    # daily_log_history — patient_id
    _safe_create_index("ix_daily_log_history_patient_id", "daily_log_history", ["patient_id"])

    # doctor_patient — patient_id, doctor_id, assigned_by_user_id
    _safe_create_index("ix_doctor_patient_patient_id", "doctor_patient", ["patient_id"])
    _safe_create_index("ix_doctor_patient_doctor_id", "doctor_patient", ["doctor_id"])
    _safe_create_index("ix_doctor_patient_assigned_by_user_id", "doctor_patient", ["assigned_by_user_id"])

    # doctor_actions — patient_id, plan_id, doctor_id
    _safe_create_index("ix_doctor_actions_patient_id", "doctor_actions", ["patient_id"])
    _safe_create_index("ix_doctor_actions_plan_id", "doctor_actions", ["plan_id"])
    _safe_create_index("ix_doctor_actions_doctor_id", "doctor_actions", ["doctor_id"])

    # rehab_plans — parent_plan_id, approved_by_id
    _safe_create_index("ix_rehab_plans_parent_plan_id", "rehab_plans", ["parent_plan_id"])
    _safe_create_index("ix_rehab_plans_approved_by_id", "rehab_plans", ["approved_by_id"])

    # ================================================================
    # GROUP 2: Messaging & notifications
    # ================================================================

    # messages — doctor_patient_id, sender_id
    _safe_create_index("ix_messages_doctor_patient_id", "messages", ["doctor_patient_id"])
    _safe_create_index("ix_messages_sender_id", "messages", ["sender_id"])

    # message_templates — doctor_id
    _safe_create_index("ix_message_templates_doctor_id", "message_templates", ["doctor_id"])

    # notifications — status (single), composite (user + status + created_at)
    _safe_create_index("ix_notifications_status", "notifications", ["status"])
    _safe_create_index(
        "ix_notifications_user_status_created",
        "notifications",
        ["user_id", "status", "created_at"],
    )

    # ================================================================
    # GROUP 3: Alerts & safety
    # ================================================================

    # alerts — acknowledged_by, resolved_by
    _safe_create_index("ix_alerts_acknowledged_by", "alerts", ["acknowledged_by"])
    _safe_create_index("ix_alerts_resolved_by", "alerts", ["resolved_by"])

    # adverse_events — patient_id, plan_id, exercise_id, task_id, reviewed_by_id
    _safe_create_index("ix_adverse_events_patient_id", "adverse_events", ["patient_id"])
    _safe_create_index("ix_adverse_events_plan_id", "adverse_events", ["plan_id"])
    _safe_create_index("ix_adverse_events_exercise_id", "adverse_events", ["exercise_id"])
    _safe_create_index("ix_adverse_events_task_id", "adverse_events", ["task_id"])
    _safe_create_index("ix_adverse_events_reviewed_by_id", "adverse_events", ["reviewed_by_id"])

    # adverse_event_feedback — plan_id
    _safe_create_index("ix_adverse_event_feedback_plan_id", "adverse_event_feedback", ["plan_id"])

    # ================================================================
    # GROUP 4: Outcome tracking & compliance
    # ================================================================

    # outcome_assessments — plan_id, assessed_by
    _safe_create_index("ix_outcome_assessments_plan_id", "outcome_assessments", ["plan_id"])
    _safe_create_index("ix_outcome_assessments_assessed_by", "outcome_assessments", ["assessed_by"])

    # compliance_logs — task_id, plan_id
    _safe_create_index("ix_compliance_logs_task_id", "compliance_logs", ["task_id"])
    _safe_create_index("ix_compliance_logs_plan_id", "compliance_logs", ["plan_id"])

    # progress_snapshots — plan_id
    _safe_create_index("ix_progress_snapshots_plan_id", "progress_snapshots", ["plan_id"])

    # ================================================================
    # GROUP 5: Gamification & caregivers
    # ================================================================

    # patient_badges — badge_id
    _safe_create_index("ix_patient_badges_badge_id", "patient_badges", ["badge_id"])

    # caregiver_links — caregiver_user_id
    _safe_create_index("ix_caregiver_links_caregiver_user_id", "caregiver_links", ["caregiver_user_id"])

    # caregiver_alerts — patient_id
    _safe_create_index("ix_caregiver_alerts_patient_id", "caregiver_alerts", ["patient_id"])

    # ================================================================
    # GROUP 6: Teleconsultation & scheduling
    # ================================================================

    # teleconsult_reminders — session_id
    _safe_create_index("ix_teleconsult_reminders_session_id", "teleconsult_reminders", ["session_id"])

    # medication_schedules — set_by
    _safe_create_index("ix_medication_schedules_set_by", "medication_schedules", ["set_by"])

    # ================================================================
    # GROUP 7: Medications & invites
    # ================================================================

    # patient_medications — entered_by
    _safe_create_index("ix_patient_medications_entered_by", "patient_medications", ["entered_by"])

    # invite_tokens — doctor_id, patient_id, rehab_plan_id
    _safe_create_index("ix_invite_tokens_doctor_id", "invite_tokens", ["doctor_id"])
    _safe_create_index("ix_invite_tokens_patient_id", "invite_tokens", ["patient_id"])
    _safe_create_index("ix_invite_tokens_rehab_plan_id", "invite_tokens", ["rehab_plan_id"])

    # ================================================================
    # GROUP 8: Nurse visits & MDT
    # ================================================================

    # nurse_visits — patient_id
    _safe_create_index("ix_nurse_visits_patient_id", "nurse_visits", ["patient_id"])

    # mdt_teams — lead_doctor_id
    _safe_create_index("ix_mdt_teams_lead_doctor_id", "mdt_teams", ["lead_doctor_id"])

    # mdt_members — user_id
    _safe_create_index("ix_mdt_members_user_id", "mdt_members", ["user_id"])

    # mdt_meetings — created_by
    _safe_create_index("ix_mdt_meetings_created_by", "mdt_meetings", ["created_by"])

    # mdt_notes — meeting_id, author_id
    _safe_create_index("ix_mdt_notes_meeting_id", "mdt_notes", ["meeting_id"])
    _safe_create_index("ix_mdt_notes_author_id", "mdt_notes", ["author_id"])

    # ================================================================
    # GROUP 9: Evidence & plan lineage
    # ================================================================

    # eb_doctor_updates — evidence_id
    _safe_create_index("ix_eb_doctor_updates_evidence_id", "eb_doctor_updates", ["evidence_id"])

    # plan_lineage — plan_id
    _safe_create_index("ix_plan_lineage_plan_id", "plan_lineage", ["plan_id"])

    # safe_fallback_used_log — fallback_id
    _safe_create_index("ix_safe_fallback_used_log_fallback_id", "safe_fallback_used_log", ["fallback_id"])

    # ================================================================
    # GROUP 10: Remaining FK indexes
    # ================================================================

    # rehab_progress — paused_by_id
    _safe_create_index("ix_rehab_progress_paused_by_id", "rehab_progress", ["paused_by_id"])

    # plan_exercises — exercise_video_id
    _safe_create_index("ix_plan_exercises_exercise_video_id", "plan_exercises", ["exercise_video_id"])

    # patient_vital_signs — recorded_by
    _safe_create_index("ix_patient_vital_signs_recorded_by", "patient_vital_signs", ["recorded_by"])

    # doctor_clinic_memberships — invited_by_user_id
    _safe_create_index("ix_doctor_clinic_memberships_invited_by_user_id", "doctor_clinic_memberships", ["invited_by_user_id"])

    # dpi_assessments — assessed_by
    _safe_create_index("ix_dpi_assessments_assessed_by", "dpi_assessments", ["assessed_by"])


# ── downgrade ───────────────────────────────────────────────────────────────
def downgrade() -> None:
    # Drop in reverse order of creation
    _safe_drop_index("ix_dpi_assessments_assessed_by")
    _safe_drop_index("ix_doctor_clinic_memberships_invited_by_user_id")
    _safe_drop_index("ix_patient_vital_signs_recorded_by")
    _safe_drop_index("ix_plan_exercises_exercise_video_id")
    _safe_drop_index("ix_rehab_progress_paused_by_id")
    _safe_drop_index("ix_safe_fallback_used_log_fallback_id")
    _safe_drop_index("ix_plan_lineage_plan_id")
    _safe_drop_index("ix_eb_doctor_updates_evidence_id")
    _safe_drop_index("ix_mdt_notes_author_id")
    _safe_drop_index("ix_mdt_notes_meeting_id")
    _safe_drop_index("ix_mdt_meetings_created_by")
    _safe_drop_index("ix_mdt_members_user_id")
    _safe_drop_index("ix_mdt_teams_lead_doctor_id")
    _safe_drop_index("ix_nurse_visits_patient_id")
    _safe_drop_index("ix_invite_tokens_rehab_plan_id")
    _safe_drop_index("ix_invite_tokens_patient_id")
    _safe_drop_index("ix_invite_tokens_doctor_id")
    _safe_drop_index("ix_patient_medications_entered_by")
    _safe_drop_index("ix_medication_schedules_set_by")
    _safe_drop_index("ix_teleconsult_reminders_session_id")
    _safe_drop_index("ix_caregiver_alerts_patient_id")
    _safe_drop_index("ix_caregiver_links_caregiver_user_id")
    _safe_drop_index("ix_patient_badges_badge_id")
    _safe_drop_index("ix_progress_snapshots_plan_id")
    _safe_drop_index("ix_compliance_logs_plan_id")
    _safe_drop_index("ix_compliance_logs_task_id")
    _safe_drop_index("ix_outcome_assessments_assessed_by")
    _safe_drop_index("ix_outcome_assessments_plan_id")
    _safe_drop_index("ix_adverse_event_feedback_plan_id")
    _safe_drop_index("ix_adverse_events_reviewed_by_id")
    _safe_drop_index("ix_adverse_events_task_id")
    _safe_drop_index("ix_adverse_events_exercise_id")
    _safe_drop_index("ix_adverse_events_plan_id")
    _safe_drop_index("ix_adverse_events_patient_id")
    _safe_drop_index("ix_alerts_resolved_by")
    _safe_drop_index("ix_alerts_acknowledged_by")
    _safe_drop_index("ix_notifications_user_status_created")
    _safe_drop_index("ix_notifications_status")
    _safe_drop_index("ix_message_templates_doctor_id")
    _safe_drop_index("ix_messages_sender_id")
    _safe_drop_index("ix_messages_doctor_patient_id")
    _safe_drop_index("ix_rehab_plans_approved_by_id")
    _safe_drop_index("ix_rehab_plans_parent_plan_id")
    _safe_drop_index("ix_doctor_actions_doctor_id")
    _safe_drop_index("ix_doctor_actions_plan_id")
    _safe_drop_index("ix_doctor_actions_patient_id")
    _safe_drop_index("ix_doctor_patient_assigned_by_user_id")
    _safe_drop_index("ix_doctor_patient_doctor_id")
    _safe_drop_index("ix_doctor_patient_patient_id")
    _safe_drop_index("ix_daily_log_history_patient_id")
    _safe_drop_index("ix_daily_logs_patient_date")
    _safe_drop_index("ix_daily_logs_alert_acknowledged_by")
    _safe_drop_index("ix_daily_logs_log_date")
    _safe_drop_index("ix_daily_logs_patient_id")
