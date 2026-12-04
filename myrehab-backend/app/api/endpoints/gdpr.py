"""
GDPR Data Portability — Article 20 Compliance
================================================
Patient right to receive personal data in machine-readable format.

Endpoints:
  POST /api/gdpr/export          — Full data export (JSON)
  POST /api/gdpr/delete          — Right to erasure (Article 17)

Neither the export nor the erasure carries a patient consent-for-AI record: there is
none (owner decision 2026-10-09, alembic v1214_drop_ai_consent_table). The doctor's
confirmation of a plan is the gate before a patient sees it.
"""

import logging
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, joinedload

from app.db.database import get_db
from app.api.deps import get_current_user, get_current_clinic_id
from app.models.user import User
from app.models.patient import Patient
from app.models.rehab_plan import RehabPlan
from app.models.plan_exercise import PlanExercise
from app.models.ai_audit_log import AIAuditLog
from app.models.user_session import UserSession

from app.schemas.responses import (
    GdprDeletionResponse,
    GdprExportResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter()


@router.post("/export", response_model=GdprExportResponse)
def export_patient_data(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    GDPR Article 20 — Full data export in machine-readable JSON.
    Includes: personal data, plans, exercises, audit trail.
    """
    patient = (
        db.query(Patient)
        .options(joinedload(Patient.user))
        .filter(
            Patient.user_id == current_user.id,
            Patient.clinic_id == clinic_id,
        )
        .first()
    )
    if not patient:
        raise HTTPException(404, "No patient record found")

    # Collect all patient data
    plans = db.query(RehabPlan).filter(RehabPlan.patient_id == patient.id).all()

    # Batch load all exercises for all plans
    plan_ids = [p.id for p in plans]
    all_exercises = (
        db.query(PlanExercise).filter(PlanExercise.plan_id.in_(plan_ids)).all() if plan_ids else []
    )
    exercises_by_plan = {}
    for e in all_exercises:
        exercises_by_plan.setdefault(e.plan_id, []).append(e)
    plan_data = []
    # A REJECTED PLAN IS NOT A PRESCRIPTION.
    #
    # This export is a data-subject access response, so the patient IS entitled
    # to know that a draft, rejected or safety-BLOCKED plan exists and what it
    # said -- deleting it from the export would be the wrong fix. But it was
    # rendered with exactly the same shape as a live plan: `exercises` with
    # sets, reps and phase numbers, and nothing on the record that a patient
    # would read as "do not do this". A patient who exported their data received
    # the exercise prescription from a plan their doctor had REJECTED, or that
    # the acute safety gate had BLOCKED, in a form they could follow.
    #
    # `is_patient_visible` is the codebase's single source of truth for "may a
    # patient act on this plan" (domain/plan/lifecycle.py). The export now
    # states that answer per plan, in the record itself, and withholds the
    # actionable dosing for plans that never became a prescription. The clinical
    # content of the record -- that the plan existed, its diagnosis, its safety
    # verdict, and which exercises were considered -- is preserved in full.
    from app.domain.plan.lifecycle import is_patient_visible

    for plan in plans:
        exercises = exercises_by_plan.get(plan.id, [])
        actionable = bool(is_patient_visible(plan.status))
        plan_data.append(
            {
                "plan_id": plan.id,
                "diagnosis": plan.diagnosis,
                "status": plan.status,
                # Unambiguous, and machine-readable for any client that renders
                # this file: never infer "safe to follow" from `status` alone.
                "patient_actionable": actionable,
                "not_a_prescription_reason": (
                    None
                    if actionable
                    else (
                        "This plan was never approved for you to follow. It is included "
                        "because it is part of your record. Do not perform these "
                        "exercises. Ask your doctor if you have questions."
                    )
                ),
                "total_phases": plan.total_phases,
                "duration_weeks": plan.duration_weeks,
                "safety_verdict": plan.safety_verdict,
                "engine_version": plan.engine_version,
                "created_at": plan.created_at.isoformat() if plan.created_at else None,
                "exercises": [
                    {
                        "exercise_id": e.exercise_id,
                        "exercise_name": e.exercise_name,
                        "phase_number": e.phase_number,
                        # Dosing is withheld for a plan that is not a
                        # prescription. The exercise is still named, so the
                        # record is complete and the patient can see what was
                        # considered; what is removed is the part that reads as
                        # an instruction to perform it.
                        "sets": e.sets if actionable else None,
                        "reps": e.reps if actionable else None,
                    }
                    for e in exercises
                ],
            }
        )

    # AI audit trail for this patient
    audits = (
        db.query(AIAuditLog)
        .filter(AIAuditLog.patient_id == patient.id)
        .order_by(AIAuditLog.timestamp.desc())
        .limit(200)
        .all()
    )

    audit_data = [
        {
            "audit_id": a.audit_id,
            "action_type": a.action_type,
            "timestamp": a.timestamp.isoformat() if a.timestamp else None,
            "model_name": a.model_name,
            "engine_version": a.engine_version,
            "status": a.status,
        }
        for a in audits
    ]

    export = {
        "export_version": "1.0",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "data_controller": "UzCure Platform",
        "legal_basis": "GDPR Article 20 - Right to Data Portability",
        "patient": {
            "id": patient.id,
            "name": patient.user.full_name if patient.user else None,
            "phone": patient.user.phone if patient.user else None,
            "diagnosis": patient.diagnosis,
            "primary_language": patient.primary_language,
            "created_at": patient.created_at.isoformat() if patient.created_at else None,
        },
        "rehabilitation_plans": plan_data,
        "ai_audit_trail": audit_data,
    }

    logger.info(
        f"[GDPR] Data export for patient {patient.id} ({len(plan_data)} plans, {len(audit_data)} audits)"
    )
    return export


def _erase_usage_rows(patient_id: int) -> int:
    """Delete every llm_usage_logs row carrying this patient_id, whatever its clinic.

    A SYSTEM write, like llm_router._record_subtask_usage. The request's clinic
    policy (v1132) hides a row whose clinic_id is NULL (legacy and platform
    rows), and a DELETE skips a hidden row without error. patient_id alone names
    this patient's rows. Its own transaction; the caller's context is restored
    in the finally.
    """
    from sqlalchemy import text

    from app.db import database
    from app.db.rls_session import (
        reset_current_clinic,
        reset_web_scope,
        set_current_clinic,
        set_web_scope,
    )

    clinic_token = set_current_clinic(None)
    scope_token = set_web_scope(False)
    try:
        with database.SessionLocal() as system_db:
            deleted = system_db.execute(
                text("DELETE FROM llm_usage_logs WHERE patient_id = :pid"), {"pid": patient_id}
            ).rowcount
            system_db.commit()
            return deleted
    finally:
        reset_web_scope(scope_token)
        reset_current_clinic(clinic_token)


@router.post("/delete", response_model=GdprDeletionResponse)
def request_data_deletion(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    GDPR Article 17 — Right to Erasure.
    Anonymizes patient data while preserving aggregate audit trail.
    """
    patient = (
        db.query(Patient)
        .options(joinedload(Patient.user))
        .filter(
            Patient.user_id == current_user.id,
            Patient.clinic_id == clinic_id,
        )
        .first()
    )
    if not patient:
        raise HTTPException(404, "No patient record found")

    # Anonymize: PHI lives on user; clinical context lives on patient.
    if patient.user is not None:
        patient.user.full_name = f"DELETED_{patient.id}"
        patient.user.phone = None
    patient.diagnosis = "DELETED"

    # Anonymize audit logs (keep for regulatory compliance, remove PHI)
    audits = db.query(AIAuditLog).filter(AIAuditLog.patient_id == patient.id).all()
    for audit in audits:
        audit.input_summary = "DELETED_GDPR"
        audit.output_summary = "DELETED_GDPR"
        audit.input_data = None
        audit.output_data = None

    # Delete all patient-linked records from remaining tables
    from sqlalchemy import text

    pid = patient.id
    _deleted_counts = {}

    # Plan-linked data (must delete before plans)
    # C-02 FIX: Pre-built SQL - no f-strings touch SQL queries
    _PLAN_DELETE_QUERIES = {
        "plan_exercises": text(
            "DELETE FROM plan_exercises WHERE plan_id IN (SELECT id FROM rehab_plans WHERE patient_id = :pid)"
        ),
        "rehab_phases": text(
            "DELETE FROM rehab_phases WHERE plan_id IN (SELECT id FROM rehab_plans WHERE patient_id = :pid)"
        ),
        # plan_item_evidence.plan_id is a UUID keyed to evidence_ledger.plan_id,
        # NOT rehab_plans.id (integer) — join through evidence_ledger.
        "plan_item_evidence": text(
            "DELETE FROM plan_item_evidence WHERE plan_id IN "
            "(SELECT plan_id FROM evidence_ledger WHERE patient_id = :pid)"
        ),
        "plan_visibility_rules": text(
            "DELETE FROM plan_visibility_rules WHERE plan_id IN (SELECT id FROM rehab_plans WHERE patient_id = :pid)"
        ),
        "plan_expiration": text(
            "DELETE FROM plan_expiration WHERE plan_id IN (SELECT id FROM rehab_plans WHERE patient_id = :pid)"
        ),
        "plan_delivery_confirmation": text(
            "DELETE FROM plan_delivery_confirmation WHERE plan_id IN (SELECT id FROM rehab_plans WHERE patient_id = :pid)"
        ),
        "doctor_signoffs": text(
            "DELETE FROM doctor_signoffs WHERE plan_id IN (SELECT id FROM rehab_plans WHERE patient_id = :pid)"
        ),
    }
    # Each delete runs in its own SAVEPOINT: in Postgres a single failing
    # statement aborts the whole transaction, so without per-statement rollback
    # one bad DELETE (e.g. a type mismatch or a since-removed table) poisons the
    # transaction and the entire erasure fails. begin_nested() isolates each.
    for tbl, query in _PLAN_DELETE_QUERIES.items():
        try:
            with db.begin_nested():
                r = db.execute(query, {"pid": pid})
            _deleted_counts[tbl] = r.rowcount
        except Exception as e:
            logger.warning(f"[GDPR] Skipping {tbl}: {e}")

    # Patient-linked data
    # C-02 FIX: Pre-built SQL - each table has its own text() object
    _PATIENT_DELETE_QUERIES = {
        # Sessions must be erased before rehab_plans. The session->plan FK is
        # deliberately RESTRICT so no other deletion path can silently destroy
        # the clinical lineage of a retained outcome.
        "rehab_session_lineage_archive": text(
            "DELETE FROM rehab_session_lineage_archive WHERE patient_id = :pid"
        ),
        # The four proven to survive a successful 200 (seeded, then read back).
        # patient_identifiers is the national identifier: leaving it behind makes an
        # "erased" record trivially re-identifiable, which is not an erasure at all.
        # All four are leaf children of patients, so they carry no ordering
        # constraint of their own. They were missed because every one of them
        # declares ondelete="CASCADE" and NOT ONE of those cascades fires -- erasure
        # retains the patient row on purpose, so a table is erased only if a human
        # remembered to list it here. tests/api/test_erasure_reaches_every_patient_
        # table.py now fails when a new patient_id table is in neither list.
        "patient_identifiers": text("DELETE FROM patient_identifiers WHERE patient_id = :pid"),
        "patient_aliases": text("DELETE FROM patient_aliases WHERE patient_id = :pid"),
        "patient_vital_signs": text("DELETE FROM patient_vital_signs WHERE patient_id = :pid"),
        "patient_lab_results": text("DELETE FROM patient_lab_results WHERE patient_id = :pid"),
        "rehab_sessions": text("DELETE FROM rehab_sessions WHERE patient_id = :pid"),
        "daily_tasks": text("DELETE FROM daily_tasks WHERE patient_id = :pid"),
        "daily_logs": text("DELETE FROM daily_logs WHERE patient_id = :pid"),
        "daily_log_history": text("DELETE FROM daily_log_history WHERE patient_id = :pid"),
        # messages link to a patient via doctor_patient_id (no patient_id column);
        # deleted before doctor_patient below. (The prior `WHERE patient_id`
        # silently errored and skipped — leaving the patient's messages un-erased.)
        "messages": text(
            "DELETE FROM messages WHERE doctor_patient_id IN "
            "(SELECT id FROM doctor_patient WHERE patient_id = :pid)"
        ),
        "notifications": text("DELETE FROM notifications WHERE patient_id = :pid"),
        # notification_preferences is keyed by user_id, not patient_id.
        "notification_preferences": text(
            "DELETE FROM notification_preferences WHERE user_id = "
            "(SELECT user_id FROM patients WHERE id = :pid)"
        ),
        "nurse_visits": text("DELETE FROM nurse_visits WHERE patient_id = :pid"),
        "baseline_assessments": text("DELETE FROM baseline_assessments WHERE patient_id = :pid"),
        "patient_allergies": text("DELETE FROM patient_allergies WHERE patient_id = :pid"),
        "patient_medications": text("DELETE FROM patient_medications WHERE patient_id = :pid"),
        "patient_goals": text("DELETE FROM patient_goals WHERE patient_id = :pid"),
        "patient_analytics_daily": text(
            "DELETE FROM patient_analytics_daily WHERE patient_id = :pid"
        ),
        "patient_points": text("DELETE FROM patient_points WHERE patient_id = :pid"),
        "patient_badges": text("DELETE FROM patient_badges WHERE patient_id = :pid"),
        "point_transactions": text("DELETE FROM point_transactions WHERE patient_id = :pid"),
        "outcome_assessments": text("DELETE FROM outcome_assessments WHERE patient_id = :pid"),
        "progress_snapshots": text("DELETE FROM progress_snapshots WHERE patient_id = :pid"),
        # teleconsult_reminders are keyed by session_id → must be deleted BEFORE
        # their teleconsult_sessions (the prior `WHERE patient_id` errored and
        # skipped). No standalone `alerts` table exists — alerts are `notifications`
        # (reference_type='alert'), already erased above; the dead entry only errored.
        "teleconsult_reminders": text(
            "DELETE FROM teleconsult_reminders WHERE session_id IN "
            "(SELECT id FROM teleconsult_sessions WHERE patient_id = :pid)"
        ),
        "teleconsult_sessions": text("DELETE FROM teleconsult_sessions WHERE patient_id = :pid"),
        "caregiver_alerts": text("DELETE FROM caregiver_alerts WHERE patient_id = :pid"),
        "caregiver_links": text("DELETE FROM caregiver_links WHERE patient_id = :pid"),
        "task_schedules": text("DELETE FROM task_schedules WHERE patient_id = :pid"),
        "evidence_ledger": text("DELETE FROM evidence_ledger WHERE patient_id = :pid"),
        "plan_lineage": text("DELETE FROM plan_lineage WHERE patient_id = :pid"),
        "dpi_assessments": text("DELETE FROM dpi_assessments WHERE patient_id = :pid"),
        "adverse_events": text("DELETE FROM adverse_events WHERE patient_id = :pid"),
        "adverse_event_feedback": text(
            "DELETE FROM adverse_event_feedback WHERE patient_id = :pid"
        ),
        "doctor_patient": text("DELETE FROM doctor_patient WHERE patient_id = :pid"),
        "safe_fallback_used_log": text(
            "DELETE FROM safe_fallback_used_log WHERE patient_id = :pid"
        ),
        "rehab_progress": text("DELETE FROM rehab_progress WHERE patient_id = :pid"),
        "universal_assessments": text("DELETE FROM universal_assessments WHERE patient_id = :pid"),
        "compliance_logs": text("DELETE FROM compliance_logs WHERE patient_id = :pid"),
        "patient_consent_records": text(
            "DELETE FROM patient_consent_records WHERE patient_id = :pid"
        ),
        "active_plan_mutex": text("DELETE FROM active_plan_mutex WHERE patient_id = :pid"),
        # llm_usage_logs is erased by _erase_usage_rows below, as a system write.
        "doctor_actions": text("DELETE FROM doctor_actions WHERE patient_id = :pid"),
        "invite_tokens": text("DELETE FROM invite_tokens WHERE patient_id = :pid"),
        # P1-10 FIX: GDPR Art.17 - missing patient tables
        "pilot_study_participants": text(
            "DELETE FROM pilot_study_participants WHERE patient_id = :pid"
        ),
        "mdt_notes": text(
            "DELETE FROM mdt_notes WHERE meeting_id IN (SELECT id FROM mdt_meetings WHERE patient_id = :pid)"
        ),
        "mdt_meetings": text("DELETE FROM mdt_meetings WHERE patient_id = :pid"),
    }
    for tbl, query in _PATIENT_DELETE_QUERIES.items():
        try:
            with db.begin_nested():
                r = db.execute(query, {"pid": pid})
            _deleted_counts[tbl] = r.rowcount
        except Exception as e:
            logger.debug(f"[GDPR] Skipping {tbl}: {e}")
    # Its own pool connection, so it can fail alone (a pool-exhaustion timeout).
    # The rows then remain, and the response says so instead of "completed".
    incomplete_steps = []
    try:
        _deleted_counts["llm_usage_logs"] = _erase_usage_rows(pid)
    except Exception as e:
        logger.warning(f"[GDPR] Skipping llm_usage_logs: {type(e).__name__}")
        incomplete_steps.append("llm_usage_logs")

    # User-linked data (use user_id)
    # C-02 FIX: Pre-built SQL
    _USER_DELETE_QUERIES = {
        "messages": text("DELETE FROM messages WHERE sender_id = :uid"),
    }
    for tbl, query in _USER_DELETE_QUERIES.items():
        try:
            with db.begin_nested():
                db.execute(query, {"uid": current_user.id})
        except Exception:
            pass

    # Delete rehab plans last (after plan-linked data)
    try:
        with db.begin_nested():
            r = db.execute(text("DELETE FROM rehab_plans WHERE patient_id = :pid"), {"pid": pid})
        _deleted_counts["rehab_plans"] = r.rowcount
    except Exception as e:
        logger.error(f"[GDPR] Failed to delete rehab_plans: {e}")

    logger.info(f"[GDPR] Deletion summary for patient {pid}: {_deleted_counts}")

    # P1-8 FIX: Deactivate User account, clear credentials, revoke sessions
    user = db.query(User).filter(User.id == current_user.id).first()
    if user:
        user.is_active = False
        user.hashed_password = "DELETED_GDPR"
        # Revoke all active sessions
        sessions = (
            db.query(UserSession)
            .filter(UserSession.user_id == user.id, UserSession.revoked_at == None)
            .all()
        )
        now_str = datetime.now(timezone.utc).isoformat()
        for sess in sessions:
            sess.revoked_at = now_str

    db.commit()

    logger.info(
        f"[GDPR] Data deletion for patient {patient.id}, user {current_user.id} deactivated"
    )
    message = (
        "Personal data anonymized. Aggregate audit records retained for regulatory compliance."
    )
    if incomplete_steps:
        message += f" Not erased: {', '.join(incomplete_steps)}."
    return {
        "status": "incomplete" if incomplete_steps else "completed",
        "patient_id": patient.id,
        "action": "anonymized",
        "message": message,
        "incomplete_steps": incomplete_steps,
    }
