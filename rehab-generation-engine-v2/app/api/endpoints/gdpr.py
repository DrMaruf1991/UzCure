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
from contextlib import contextmanager
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session, joinedload

from app.db.database import get_db
from app.db.ledger_erasure import ERASE_LEDGER_SQL, ERASE_SIGNOFFS_SQL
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


@contextmanager
def _system_session():
    """A session outside the request's tenant: no clinic, not web-scoped.

    The erasure is authorised by the request (the patient is the caller, found in
    the caller's clinic) and every statement below is keyed by that patient's id
    alone. It must not run under the caller's row policies: a DELETE skips a row
    it cannot see WITHOUT an error, so a policy-hidden row survives a "completed"
    erasure. Proven for llm_usage_logs (a NULL-clinic row) and for notifications
    about the patient addressed to their doctor, which the recipient policy hides
    from the patient's own session (recipient-scoped RLS). Under the strict
    policy this session declares the system bypass, as every background job does.
    The caller's context is restored in the finally.
    """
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
            yield system_db
    finally:
        reset_web_scope(scope_token)
        reset_current_clinic(clinic_token)


def _erase_usage_rows(patient_id: int) -> int:
    """Delete every llm_usage_logs row carrying this patient_id, whatever its clinic.

    A SYSTEM write, like llm_router._record_subtask_usage. Its own pool
    connection and transaction, so it can fail alone (a pool-exhaustion timeout).
    """
    with _system_session() as system_db:
        deleted = system_db.execute(
            text("DELETE FROM llm_usage_logs WHERE patient_id = :pid"), {"pid": patient_id}
        ).rowcount
        system_db.commit()
        return deleted


# C-02: pre-built SQL, no f-strings touch a query. ORDER MATTERS: children before
# the rows they reference. Every statement is keyed by :pid (the patient) or
# :uid (the patient's user). Each is one named step; a step that raises is
# reported in `incomplete_steps`, never swallowed.
_ERASURE_STEPS: tuple[tuple[str, object], ...] = (
    # -- Plan-linked rows --
    (
        "plan_exercises",
        text(
            "DELETE FROM plan_exercises WHERE plan_id IN "
            "(SELECT id FROM rehab_plans WHERE patient_id = :pid)"
        ),
    ),
    (
        "rehab_phases",
        text(
            "DELETE FROM rehab_phases WHERE plan_id IN "
            "(SELECT id FROM rehab_plans WHERE patient_id = :pid)"
        ),
    ),
    # plan_item_evidence.plan_id, plan_expiration.plan_id and doctor_signoffs.plan_id
    # are the evidence_ledger UUID, NOT rehab_plans.id (integer): comparing them
    # to rehab_plans.id failed with `uuid = integer` on every erasure (E4-3).
    (
        "plan_item_evidence",
        text(
            "DELETE FROM plan_item_evidence WHERE plan_id IN "
            "(SELECT plan_id FROM evidence_ledger WHERE patient_id = :pid)"
        ),
    ),
    (
        "plan_visibility_rules",
        text(
            "DELETE FROM plan_visibility_rules WHERE plan_id IN "
            "(SELECT id FROM rehab_plans WHERE patient_id = :pid)"
        ),
    ),
    (
        "plan_expiration",
        text(
            "DELETE FROM plan_expiration WHERE patient_id = :pid OR plan_id IN "
            "(SELECT plan_id FROM evidence_ledger WHERE patient_id = :pid)"
        ),
    ),
    (
        "plan_delivery_confirmation",
        text(
            "DELETE FROM plan_delivery_confirmation WHERE plan_id IN "
            "(SELECT id FROM rehab_plans WHERE patient_id = :pid)"
        ),
    ),
    # The sign-off and the ledger are PSEUDONYMISED, not deleted: who approved
    # which plan hash, when, and the HMAC that proves it stay; the clinical
    # content goes. Why, and what the immutability trigger allows:
    # app/db/ledger_erasure.py.
    ("doctor_signoffs", ERASE_SIGNOFFS_SQL),
    ("evidence_ledger", ERASE_LEDGER_SQL),
    # -- The generation's own records (DB-1) --
    # Deleting the job deletes, by ON DELETE CASCADE (v1150), its calls (the full
    # prompts and responses), its event trail, media previews and request
    # receipts. Media and receipts carry patient_id and are named too.
    # An education review attests one card for this patient's job and plan; it
    # authorises nothing once they are gone (v1195 cascades it with either).
    (
        "patient_education_reviews",
        text("DELETE FROM patient_education_reviews WHERE patient_id = :pid"),
    ),
    ("plan_generation_media", text("DELETE FROM plan_generation_media WHERE patient_id = :pid")),
    (
        "plan_media_url_submissions",
        text("DELETE FROM plan_media_url_submissions WHERE patient_id = :pid"),
    ),
    (
        "plan_generation_request_receipts",
        text("DELETE FROM plan_generation_request_receipts WHERE patient_id = :pid"),
    ),
    ("plan_generation_jobs", text("DELETE FROM plan_generation_jobs WHERE patient_id = :pid")),
    (
        "plan_generation_episodes",
        text("DELETE FROM plan_generation_episodes WHERE patient_id = :pid"),
    ),
    # -- Patient-linked rows --
    # Sessions must be erased before rehab_plans. The session->plan FK is
    # deliberately RESTRICT so no other deletion path can silently destroy
    # the clinical lineage of a retained outcome.
    (
        "rehab_session_lineage_archive",
        text("DELETE FROM rehab_session_lineage_archive WHERE patient_id = :pid"),
    ),
    # patient_identifiers is the national identifier: leaving it behind makes an
    # "erased" record trivially re-identifiable. Erasure retains the patient
    # row, so no ON DELETE CASCADE from patients ever fires: a table is erased
    # only if it is listed here (tests/api/test_erasure_reaches_every_patient_table.py).
    ("patient_identifiers", text("DELETE FROM patient_identifiers WHERE patient_id = :pid")),
    ("patient_aliases", text("DELETE FROM patient_aliases WHERE patient_id = :pid")),
    ("patient_vital_signs", text("DELETE FROM patient_vital_signs WHERE patient_id = :pid")),
    ("patient_lab_results", text("DELETE FROM patient_lab_results WHERE patient_id = :pid")),
    ("rehab_sessions", text("DELETE FROM rehab_sessions WHERE patient_id = :pid")),
    ("daily_tasks", text("DELETE FROM daily_tasks WHERE patient_id = :pid")),
    # Before daily_logs: a check-in review references its day record (RC-029).
    ("daily_log_reviews", text("DELETE FROM daily_log_reviews WHERE patient_id = :pid")),
    ("daily_logs", text("DELETE FROM daily_logs WHERE patient_id = :pid")),
    ("daily_log_history", text("DELETE FROM daily_log_history WHERE patient_id = :pid")),
    # messages link to a patient via doctor_patient_id; deleted before doctor_patient.
    (
        "messages",
        text(
            "DELETE FROM messages WHERE doctor_patient_id IN "
            "(SELECT id FROM doctor_patient WHERE patient_id = :pid)"
        ),
    ),
    # Every notification ABOUT the patient (whoever received it) and every one
    # addressed TO the patient's user.
    (
        "notifications",
        text("DELETE FROM notifications WHERE patient_id = :pid OR user_id = :uid"),
    ),
    # notification_preferences is keyed by user_id, not patient_id.
    (
        "notification_preferences",
        text(
            "DELETE FROM notification_preferences WHERE user_id = "
            "(SELECT user_id FROM patients WHERE id = :pid)"
        ),
    ),
    ("nurse_visits", text("DELETE FROM nurse_visits WHERE patient_id = :pid")),
    ("baseline_assessments", text("DELETE FROM baseline_assessments WHERE patient_id = :pid")),
    ("patient_allergies", text("DELETE FROM patient_allergies WHERE patient_id = :pid")),
    ("patient_medications", text("DELETE FROM patient_medications WHERE patient_id = :pid")),
    ("patient_goals", text("DELETE FROM patient_goals WHERE patient_id = :pid")),
    # Patient 360 clinician statements (v1228): free clinical text about the patient; erased with them.
    ("patient_clinical_entries", text("DELETE FROM patient_clinical_entries WHERE patient_id = :pid")),
    ("patient_analytics_daily", text("DELETE FROM patient_analytics_daily WHERE patient_id = :pid")),
    ("patient_points", text("DELETE FROM patient_points WHERE patient_id = :pid")),
    ("patient_badges", text("DELETE FROM patient_badges WHERE patient_id = :pid")),
    ("point_transactions", text("DELETE FROM point_transactions WHERE patient_id = :pid")),
    ("outcome_assessments", text("DELETE FROM outcome_assessments WHERE patient_id = :pid")),
    ("progress_snapshots", text("DELETE FROM progress_snapshots WHERE patient_id = :pid")),
    # teleconsult_reminders are keyed by session_id: deleted BEFORE their sessions.
    (
        "teleconsult_reminders",
        text(
            "DELETE FROM teleconsult_reminders WHERE session_id IN "
            "(SELECT id FROM teleconsult_sessions WHERE patient_id = :pid)"
        ),
    ),
    ("teleconsult_sessions", text("DELETE FROM teleconsult_sessions WHERE patient_id = :pid")),
    ("caregiver_alerts", text("DELETE FROM caregiver_alerts WHERE patient_id = :pid")),
    ("caregiver_links", text("DELETE FROM caregiver_links WHERE patient_id = :pid")),
    ("task_schedules", text("DELETE FROM task_schedules WHERE patient_id = :pid")),
    ("plan_lineage", text("DELETE FROM plan_lineage WHERE patient_id = :pid")),
    ("dpi_assessments", text("DELETE FROM dpi_assessments WHERE patient_id = :pid")),
    ("adverse_events", text("DELETE FROM adverse_events WHERE patient_id = :pid")),
    ("adverse_event_feedback", text("DELETE FROM adverse_event_feedback WHERE patient_id = :pid")),
    ("doctor_patient", text("DELETE FROM doctor_patient WHERE patient_id = :pid")),
    ("safe_fallback_used_log", text("DELETE FROM safe_fallback_used_log WHERE patient_id = :pid")),
    ("rehab_progress", text("DELETE FROM rehab_progress WHERE patient_id = :pid")),
    ("universal_assessments", text("DELETE FROM universal_assessments WHERE patient_id = :pid")),
    ("compliance_logs", text("DELETE FROM compliance_logs WHERE patient_id = :pid")),
    ("patient_consent_records", text("DELETE FROM patient_consent_records WHERE patient_id = :pid")),
    ("active_plan_mutex", text("DELETE FROM active_plan_mutex WHERE patient_id = :pid")),
    # llm_usage_logs is erased by _erase_usage_rows, in its own transaction.
    ("doctor_actions", text("DELETE FROM doctor_actions WHERE patient_id = :pid")),
    ("invite_tokens", text("DELETE FROM invite_tokens WHERE patient_id = :pid")),
    (
        "pilot_study_participants",
        text("DELETE FROM pilot_study_participants WHERE patient_id = :pid"),
    ),
    # mdt_meetings and mdt_notes carry no patient_id; the patient is on their
    # team (the former `WHERE patient_id` failed on every erasure, E4-3).
    (
        "mdt_notes",
        text(
            "DELETE FROM mdt_notes WHERE team_id IN "
            "(SELECT id FROM mdt_teams WHERE patient_id = :pid)"
        ),
    ),
    (
        "mdt_meetings",
        text(
            "DELETE FROM mdt_meetings WHERE team_id IN "
            "(SELECT id FROM mdt_teams WHERE patient_id = :pid)"
        ),
    ),
    # Messages the patient's user sent.
    ("messages_sent", text("DELETE FROM messages WHERE sender_id = :uid")),
    # Rehab plans last, after every row that references them.
    ("rehab_plans", text("DELETE FROM rehab_plans WHERE patient_id = :pid")),
)


def _erase_patient_rows(patient_id: int, user_id: int) -> tuple[dict, list]:
    """Run every erasure step as a system write. Returns (row counts, failed steps).

    Each step runs in its own SAVEPOINT: in Postgres one failing statement aborts
    the transaction, so without it one bad step would poison every later one. A
    failed step is RETURNED, so the response says the erasure is incomplete; it
    is never logged at DEBUG and forgotten (E4-3: four steps failed on every
    erasure while the endpoint answered "completed").
    """
    counts: dict[str, int] = {}
    failed: list[str] = []
    params = {"pid": patient_id, "uid": user_id}
    with _system_session() as system_db:
        for name, query in _ERASURE_STEPS:
            try:
                with system_db.begin_nested():
                    result = system_db.execute(query, params)
                counts[name] = result.rowcount
            except Exception as e:
                code = getattr(getattr(e, "orig", None), "pgcode", None)
                logger.warning("[GDPR] Erasure step %s failed: %s %s", name, type(e).__name__, code)
                failed.append(name)
        try:
            system_db.commit()
        except Exception as e:
            logger.warning("[GDPR] Erasure commit failed: %s", type(e).__name__)
            return {}, [name for name, _ in _ERASURE_STEPS]
    return counts, failed


def _erase_permission_rows(patient_id: int, user_id: int, clinic_id: int) -> dict:
    from app.services.source_permission_erasure import erase_source_permissions

    return erase_source_permissions(patient_id, user_id, clinic_id)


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

    pid = patient.id
    authenticated_user_id = current_user.id
    # The deletions run first, before this session writes (and locks) anything.
    incomplete_steps: list[str] = []
    # The owner transaction locks patient/history tables. Release the initial
    # request SELECT transaction so our two connections cannot block each other.
    db.commit()
    permission_counts = {}
    try:
        permission_counts = _erase_permission_rows(pid, authenticated_user_id, clinic_id)
    except Exception as exc:
        logger.warning("[GDPR] Permission erasure failed: %s", type(exc).__name__)
        incomplete_steps.append("source_permissions")
    try:
        _deleted_counts, failed = _erase_patient_rows(pid, current_user.id)
    except Exception as e:  # no system session at all (e.g. pool exhausted)
        logger.warning("[GDPR] Erasure did not start: %s", type(e).__name__)
        _deleted_counts, failed = {}, [name for name, _ in _ERASURE_STEPS]
    incomplete_steps.extend(failed)
    _deleted_counts.update(permission_counts)
    # Its own pool connection, so it can fail alone (a pool-exhaustion timeout).
    # The rows then remain, and the response says so instead of "completed".
    try:
        _deleted_counts["llm_usage_logs"] = _erase_usage_rows(pid)
    except Exception as e:
        logger.warning(f"[GDPR] Skipping llm_usage_logs: {type(e).__name__}")
        incomplete_steps.append("llm_usage_logs")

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

