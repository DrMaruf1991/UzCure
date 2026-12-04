"""Generation completion notices share the fenced result transaction.

The existing result-persisted event records the intent version. A paired
completion event acknowledges that every in-app/queue row was staged. If a
notification savepoint fails, the valid plan can still commit; the unpaired
intent remains recoverable from the durable job, without another LLM call.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import sessionmaker

from app.db.rls_session import (
    install_rls_session_listener,
    set_current_clinic,
    reset_current_clinic,
    set_current_user,
    reset_current_user,
)

from app.models.notification import Notification
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from app.services.notification_delivery_scope import recipient_delivery_scope
from app.services.notification_router import NotificationEvent, UnifiedNotificationRouter

logger = logging.getLogger(__name__)
NOTICE_ACK = "completion_notifications_queued"

# How far back the sweep looks for an unstaged completion notice. The scan
# joined every succeeded job ever against its events, every minute (review §5).
# ponytail: a notice still deferred after 7 days is abandoned, not alerted; alert
# on `deferred` if that ever matters.
_NOTICE_SCAN_WINDOW = timedelta(days=7)


def queue_completion_notices(
    db, *, job_id: str, doctor_id: int, patient_id: int | None, result: dict
) -> bool:
    meta = result.get("__meta") or {}
    patient_name = (result.get("plan_metadata") or {}).get("patient_name") or (
        f"#{patient_id}" if patient_id else "patient"
    )
    params = {"job_id": job_id, "patient_id": patient_id, "patient_name": patient_name}
    events = [
        NotificationEvent(
            "plan_pending_approval",
            doctor_user_id=doctor_id,
            patient_id=patient_id,
            template_key="plan_pending_ai_approval",
            template_params=params,
            severity="high",
            reference_type="plan_job",
            dedup_ref_key=f"job:{job_id}",
        )
    ]
    if meta.get("escalation_level", result.get("escalation_level")) == "escalated":
        reasons = meta.get("escalation_reasons") or result.get("escalation_reasons") or []
        reason = (
            _escalation_push_text(reasons)
            if reasons
            else f"verdict={meta.get('verdict', result.get('verdict'))}"
        )
        events.append(
            NotificationEvent(
                "plan_requires_review",
                doctor_user_id=doctor_id,
                patient_id=patient_id,
                template_key="plan_requires_review",
                template_params={**params, "reason": reason, "escalation_codes": reasons},
                severity="critical",
                reference_type="plan_job",
                dedup_ref_key=f"job:{job_id}:safety_gate",
            )
        )
    all_staged = True
    router = UnifiedNotificationRouter(db)
    for event in events:
        # This job ID is permanent. A late recovery of the second notice must
        # not duplicate the first after its rolling dedup window has expired.
        with recipient_delivery_scope(db, doctor_id):
            exists = (
                db.query(Notification.id)
                .filter(
                    Notification.user_id == doctor_id,
                    Notification.patient_id == patient_id,
                    Notification.notification_type == event.event_type,
                    Notification.dedup_key == event.dedup_ref_key,
                )
                .first()
            )
        if exists:
            continue
        delivery = router.stage(event, prepare_push=True)
        if delivery["errors"]:
            all_staged = False
            logger.error(
                "Generation notification intent deferred job_id=%s event_type=%s",
                job_id,
                event.event_type,
            )
    if all_staged:
        db.add(
            PlanGenerationEvent(
                job_id=job_id,
                from_state="succeeded",
                to_state="succeeded",
                event_type=NOTICE_ACK,
                meta={"notification_intent_version": 1},
            )
        )
    return all_staged


def reconcile_completion_notices(bind, *, limit: int = 20) -> dict:
    """Recover only versioned intents; never replay historical unmarked jobs."""
    factory = sessionmaker(bind=bind, expire_on_commit=False)
    install_rls_session_listener(factory)
    acknowledged = PlanGenerationEvent.__table__.alias("notice_ack")
    with factory() as scan:
        intent = (
            scan.query(PlanGenerationEvent.id)
            .filter(
                PlanGenerationEvent.job_id == PlanGenerationJob.id,
                PlanGenerationEvent.event_type == "result_persisted",
                PlanGenerationEvent.meta["notification_intent_version"].as_integer() == 1,
            )
            .exists()
        )
        ack = (
            scan.query(acknowledged.c.id)
            .filter(
                acknowledged.c.job_id == PlanGenerationJob.id,
                acknowledged.c.event_type == NOTICE_ACK,
            )
            .exists()
        )
        subjects = (
            scan.query(PlanGenerationJob.id, PlanGenerationJob.clinic_id)
            .filter(
                PlanGenerationJob.status == "succeeded",
                intent,
                ~ack,
                PlanGenerationJob.completed_at >= datetime.now(timezone.utc) - _NOTICE_SCAN_WINDOW,
            )
            .order_by(PlanGenerationJob.completed_at, PlanGenerationJob.id)
            .limit(max(1, min(limit, 100)))
            .all()
        )
    recovered = deferred = 0
    for job_id, clinic_id in subjects:
        clinic = set_current_clinic(clinic_id)
        actor = set_current_user(None)
        try:
            with factory() as db:
                try:
                    job = (
                        db.query(PlanGenerationJob)
                        .filter(
                            PlanGenerationJob.id == job_id,
                            PlanGenerationJob.clinic_id == clinic_id,
                            PlanGenerationJob.status == "succeeded",
                        )
                        .with_for_update(skip_locked=True)
                        .one_or_none()
                    )
                    if job is None:
                        continue
                    # Re-read after taking the lock: a competing dispatcher may
                    # have acknowledged this intent since the candidate scan.
                    if (
                        db.query(PlanGenerationEvent.id)
                        .filter(
                            PlanGenerationEvent.job_id == job_id,
                            PlanGenerationEvent.event_type == NOTICE_ACK,
                        )
                        .first()
                    ):
                        continue
                    staged = queue_completion_notices(
                        db,
                        job_id=job_id,
                        doctor_id=job.doctor_id,
                        patient_id=job.patient_id,
                        result=job.result_json or {},
                    )
                    db.commit()
                    recovered += int(staged)
                    deferred += int(not staged)
                except Exception:
                    db.rollback()
                    deferred += 1
                    logger.exception(
                        "Generation notification reconciliation failed job_id=%s", job_id
                    )
        finally:
            reset_current_user(actor)
            reset_current_clinic(clinic)
    return {"recovered": recovered, "deferred": deferred}


_ESCALATION_PUSH_LABELS = {
    "red_flag": "red flags",
    "allergy_hit": "allergy cross-check hits",
    "pregnant": "pregnancy review",
    "caution_verdict": "caution verdict",
    "block_ddi": "block-severity drug interactions",
    "deterministic_ddi": "drug interactions",
    "coverage_gap": "drug-safety facts to review",
    "unrecognized_drug": "unrecognized drugs",
    "exercise_contraindication": "exercise contraindications",
    "invented_fraction_exceeded": "AI-suggested exercises over the safe limit",
    "invented_without_video": "AI-suggested exercises without a video",
    "ungrounded_invention_withheld": "AI-suggested exercises removed for lack of evidence",
    "unverifiable_claim_withheld": "clinical warnings withheld pending review (not verifiable against current evidence)",
    "clinical_gaps_disclosed": "gaps or contradictions in the source record",
    "case_obligation_uncovered": "case obligations the plan may not carry — verify before approving",
    # Patient-data fidelity codes (audit): without these the highest-severity
    # signals rendered as the raw code string in the doctor's Tier-1 push.
    "operated_side_mismatch": "operated-side mismatch vs the case",
    "fabricated_patient_data": "invented patient data not in the case",
    "medication_omitted": "current medications missing from the plan",
    "weight_bearing_exceeded": "exercises exceed the case's weight-bearing limit",
    "stopped_medication_scheduled": "a discontinued/held medication is still scheduled",
}


def _escalation_push_text(reasons: list[dict[str, Any]]) -> str:
    """Short PHI-free notification text from structured escalation codes. The
    doctor UI renders the localized version from the codes; this is the push
    body only."""
    parts: list[str] = []
    for r in reasons:
        label = _ESCALATION_PUSH_LABELS.get(r.get("code", ""), r.get("code", ""))
        count = r.get("count")
        parts.append(f"{count} {label}" if count else label)
    return "; ".join(p for p in parts if p)
