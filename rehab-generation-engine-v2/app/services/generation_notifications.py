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
    db,
    *,
    job_id: str,
    doctor_id: int,
    patient_id: int | None,
    result: dict,
    outcome: str | None,
    pushes: list | None = None,
) -> bool:
    """Stage the job's ONE completion notice in the caller's transaction.

    ONE NOTICE PER JOB (ROOT-LEDGER S3). This used to stage two rows for an
    escalated job - `plan_pending_approval` (key `job:<id>`) and
    `plan_requires_review` (key `job:<id>:safety_gate`) - so staging's Doctor
    Today held 12 actionable notices for 6 jobs (staging-probes/S3-engine). The
    job now has one notice under the key `job:<id>`; its kind and severity are
    the strongest that apply, and a later, stronger statement about the same
    job upgrades that row in place (`_stage_job_notice`).

    THE NOTICE SAYS WHAT THE RUN REACHED (ROOT-LEDGER S2). `outcome` is the
    job's persisted typed outcome (application/generation_outcome), written in
    the same fenced UPDATE. Staging job 61560468, a provider quota stop, was
    announced "Rehabilitation plan ready for review". A technical stop is
    announced as a stopped generation; a draft that is not a completed
    four-language plan as a draft to complete; only a completed plan as ready.

    `pushes`, when given, receives the (notification_id, user_id) of every push
    prepared here, for the caller to deliver once its transaction has committed
    (E2-7: the tier-1 review notice otherwise waited for the 5-minute sweeper).
    """
    event = _completion_event(
        job_id=job_id, doctor_id=doctor_id, patient_id=patient_id, result=result, outcome=outcome
    )
    staged = _stage_job_notice(db, event, doctor_id=doctor_id, job_id=job_id, pushes=pushes)
    if staged:
        db.add(
            PlanGenerationEvent(
                job_id=job_id,
                from_state="succeeded",
                to_state="succeeded",
                event_type=NOTICE_ACK,
                meta={"notification_intent_version": 1},
            )
        )
    return staged


def job_notice_key(job_id: str) -> str:
    """The one dedup identity of a generation job's notice."""
    return f"job:{job_id}"


def _completion_event(*, job_id, doctor_id, patient_id, result, outcome) -> NotificationEvent:
    from app.features.plan_generation.application.generation_outcome import (
        COMPLETED_FOUR_LANGUAGE,
        STOPPED_TECHNICAL,
    )

    meta = result.get("__meta") or {}
    # STRUCTURAL ONLY (DC-2). The patient's name is encrypted on users; copying
    # it into a notice wrote it in plaintext into notifications.title/body/
    # template_params and the coalesce queue's title/body/metadata, and from
    # there into push payloads. A notice names the job and the patient id; the
    # recipient's own authorised view of that patient supplies who it is.
    params = {"job_id": job_id, "patient_id": patient_id}
    common = dict(
        doctor_user_id=doctor_id,
        patient_id=patient_id,
        reference_type="plan_job",
        # DC-5: the notice opens the job's review, not the patient record.
        reference_key=job_id,
        dedup_ref_key=job_notice_key(job_id),
    )
    if outcome == STOPPED_TECHNICAL:
        return NotificationEvent(
            "plan_generation_failed", template_key="plan_generation_failed",
            template_params=params, severity="high", **common,
        )
    if meta.get("escalation_level", result.get("escalation_level")) == "escalated":
        reasons = meta.get("escalation_reasons") or result.get("escalation_reasons") or []
        reason = (
            _escalation_push_text(reasons)
            if reasons
            else f"verdict={meta.get('verdict', result.get('verdict'))}"
        )
        return NotificationEvent(
            "plan_requires_review", template_key="plan_requires_review",
            template_params={**params, "reason": reason, "escalation_codes": reasons},
            severity="critical", **common,
        )
    return NotificationEvent(
        "plan_pending_approval",
        template_key=(
            "plan_pending_ai_approval" if outcome == COMPLETED_FOUR_LANGUAGE else "plan_draft_incomplete"
        ),
        template_params=params, severity="high", **common,
    )


# A job notice's strength: a stronger statement about the same job replaces a
# weaker one in place, never beside it.
_NOTICE_RANK = {"plan_pending_approval": 1, "plan_generation_failed": 1, "plan_requires_review": 2}


def _stage_job_notice(db, event: NotificationEvent, *, doctor_id: int, job_id: str, pushes=None) -> bool:
    """Stage `event` as the job's one notice, or upgrade the one it has.

    The job id is permanent: a late recovery must not duplicate a notice after
    its rolling dedup window has expired, and a second kind of notice for the
    same job is never a second row.
    """
    with recipient_delivery_scope(db, doctor_id):
        existing = (
            db.query(Notification)
            .filter(
                Notification.user_id == doctor_id,
                Notification.dedup_key == event.dedup_ref_key,
                Notification.notification_type.in_(_JOB_NOTICE_TYPES),
            )
            .order_by(Notification.id)
            .all()
        )
        if existing:
            current = max(existing, key=lambda row: _NOTICE_RANK.get(row.notification_type, 0))
            if _NOTICE_RANK.get(event.event_type, 0) > _NOTICE_RANK.get(current.notification_type, 0):
                _upgrade_in_place(db, current, event)
            return True
    delivery = UnifiedNotificationRouter(db).stage(event, prepare_push=True)
    if pushes is not None:
        pushes.extend(delivery.get("_push_notifications") or [])
    if delivery["errors"]:
        logger.error(
            "Generation notification intent deferred job_id=%s event_type=%s", job_id, event.event_type
        )
        return False
    return True


def _upgrade_in_place(db, row, event: NotificationEvent) -> None:
    """The job's notice becomes the stronger statement: the same row, a new kind
    and severity, unread again, its acknowledgement clock armed at tier 1."""
    from app.services.escalation_policy import ack_deadline_for
    from app.services.notification_router import ROUTING_RULES

    rules = ROUTING_RULES.get(event.event_type, {})
    title, body = UnifiedNotificationRouter(db)._render_stored(event)
    row.notification_type = event.event_type
    row.priority = rules.get("priority", row.priority)
    row.template_key = event.template_key
    row.template_params = event.template_params
    row.title = (title or "")[:200]
    row.body = body
    row.status = "pending"
    row.read_at = None
    row.escalation_deadline_at = ack_deadline_for(rules) if rules.get("tier") == 1 else None
    db.flush()


# The notices that ask the doctor to act on one generation job. A doctor who
# approves, rejects or cancels that job on the plan screen has acted on them.
_JOB_NOTICE_TYPES = ("plan_pending_approval", "plan_requires_review", "plan_generation_failed")


def queue_failure_notice(db, *, job_id: str) -> bool:
    """Tell the doctor that this generation stopped (DC-6).

    Only success staged a notice, so a failed generation, including one that
    had already paid for model calls, notified nobody (3/3 live failures).
    Staged in the caller's terminal transaction, structural like the
    completion notices (DC-2): the job id and the patient id, never a name or
    the failure text; the job screen states the reason in the doctor's
    language. The job's one notice (S3): key `job:<id>`. Returns whether the
    notice was staged; a failure to stage never stops the terminal write.
    """
    subject = (
        db.query(PlanGenerationJob.doctor_id, PlanGenerationJob.patient_id)
        .filter(PlanGenerationJob.id == job_id)
        .one_or_none()
    )
    if subject is None or not subject.doctor_id:
        return False
    event = NotificationEvent(
        "plan_generation_failed",
        doctor_user_id=subject.doctor_id,
        patient_id=subject.patient_id,
        template_key="plan_generation_failed",
        template_params={"job_id": job_id, "patient_id": subject.patient_id},
        severity="high",
        reference_type="plan_job",
        reference_key=job_id,
        dedup_ref_key=job_notice_key(job_id),
    )
    try:
        return _stage_job_notice(db, event, doctor_id=subject.doctor_id, job_id=job_id)
    except Exception:
        logger.exception("Generation failure notice not staged job_id=%s", job_id)
        return False


def queue_daily_budget_notice(db, *, clinic_id: int, budget_usd: float) -> int:
    """Tell the clinic's administrators its daily generation budget is reached (RC-5).

    Owner decision (ledger/decisions.md RC-5, NEVER-FAIL): reaching the budget
    raises a four-language alert to the clinic's administrators and an
    operator log; generation is never refused. Recipients are the clinic's
    active `clinic_admin` members. One notice per administrator per clinic per
    day (the dedup key carries the clinic calendar date). Staged in the
    caller's transaction; a failure to stage is logged and never stops the
    doctor's request. Returns the number of notices staged.
    """
    from app.core.clinic_time import clinic_date_of
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.user import User

    try:
        # A savepoint: on PostgreSQL a failed read would otherwise abort the
        # transaction that is recording the doctor's request.
        with db.begin_nested():
            admins = [
                row[0]
                for row in db.query(DoctorClinicMembership.doctor_user_id)
                .join(User, User.id == DoctorClinicMembership.doctor_user_id)
                .filter(
                    DoctorClinicMembership.clinic_id == clinic_id,
                    DoctorClinicMembership.status == "active",
                    User.is_active.is_(True),
                    User.role == "clinic_admin",
                )
                .order_by(DoctorClinicMembership.doctor_user_id)
                .all()
            ]
    except Exception:  # noqa: BLE001 - an alert lookup never stops a generation
        logger.exception("Daily budget notice recipients not read clinic_id=%s", clinic_id)
        return 0
    if not admins:
        logger.error("Daily budget notice has no clinic administrator clinic_id=%s", clinic_id)
        return 0
    day = clinic_date_of(datetime.now(timezone.utc)).isoformat()
    router = UnifiedNotificationRouter(db)
    staged = 0
    for admin_id in dict.fromkeys(admins):
        event = NotificationEvent(
            "generation_daily_budget_reached",
            doctor_user_id=admin_id,
            template_key="generation_daily_budget_reached",
            template_params={"clinic_id": clinic_id, "budget_usd": f"{float(budget_usd):.2f}"},
            severity="high",
            dedup_ref_key=f"clinic:{clinic_id}:daily_budget:{day}",
        )
        try:
            delivery = router.stage(event)
        except Exception:  # noqa: BLE001
            logger.exception("Daily budget notice not staged clinic_id=%s", clinic_id)
            continue
        if delivery["errors"]:
            logger.error("Daily budget notice deferred clinic_id=%s", clinic_id)
            continue
        if "dedup_suppressed" not in delivery.get("channels_attempted", []):
            staged += 1
    return staged


def close_job_notices(db, *, job_id: str, doctor_id: int) -> int:
    """The doctor acted on the job: its notices are acknowledged and resolved (E1-7).

    `plan_requires_review` is a tier-1 notice with a 120-minute acknowledgement
    deadline, and only the inbox's acknowledge/resolve endpoints set
    `acknowledged_at`. A doctor who approved or rejected the plan on the plan
    screen still left the notice open, and the escalation sweeper paged a
    clinic administrator (live 2026-10-04, notice 759 -> 767). Called in the
    same transaction as the job's decision write. Returns rows closed.
    """
    now = datetime.now(timezone.utc)
    # The job's one key (S3); the two others name notices written before it.
    keys = [job_notice_key(job_id), f"job:{job_id}:safety_gate", f"job:{job_id}:failed"]
    with recipient_delivery_scope(db, doctor_id):
        return (
            db.query(Notification)
            .filter(
                Notification.dedup_key.in_(keys),
                Notification.notification_type.in_(_JOB_NOTICE_TYPES),
                Notification.acknowledged_at.is_(None),
            )
            .update(
                {
                    Notification.acknowledged_at: now,
                    Notification.acknowledged_by: doctor_id,
                    Notification.is_resolved: True,
                    Notification.resolved_at: now,
                    Notification.resolved_by: doctor_id,
                },
                synchronize_session=False,
            )
        )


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
                        outcome=job.outcome,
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
