"""A check-in's clinician reviews and their care-team notices: recorded and projected.

RC-029. A check-in escalation used to exist only as the HTTP response of the
request that raised it: the notice outcome was discarded, later reads invented
or lost it, and a later same-day check-in overwrote the pain value the review
was caused by. The durable record is the engine `DailyLogReview` row: one per
(day record, review code), holding the triggering value and time and the notice
outcome, written in the same transaction as the notice.

This module is the review owner:
* `raise_review` records a review and decides "new information" (a new review
  code, or a pain report higher than the one that triggered the current review);
  only new information dispatches a notice, whose identity is (review, triggering
  value), so the router can deduplicate by identity and never on a timer;
* the outcome is recorded on the review together with the notice;
* `checkin_reviews` / `checkin_review` is the ONE projection behind every
  check-in response (POST /checkin/daily, /checkin/something-wrong, and the
  /today, /history and /patient/{id} reads).

No clinical threshold lives here: the pain threshold is the patient's own plan's
(`SafetyMonitor`), and "higher than the triggering report" compares the patient's
two reports with each other.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

PERSISTED = "persisted"
PERSISTED_PUSH_MUTED = "persisted_push_muted"
DEDUPLICATED = "deduplicated"
FAILED = "failed"
NOT_DISPATCHED = "not_dispatched"
MUTED = "muted"
NOT_RECORDED = "not_recorded"
NONE = "none"

_NOTIFIED = {PERSISTED, PERSISTED_PUSH_MUTED, DEDUPLICATED}
_NOT_NOTIFIED = {FAILED, NOT_DISPATCHED, MUTED}

# Review code -> the router event that carries its notice.
_EVENT_FOR_CODE = {
    "PAIN_ABOVE_PLAN_STOP_THRESHOLD": "patient_alert",
    "PLAN_STOP_THRESHOLD_UNAVAILABLE": "checkin_review",
    "patient_reported_concern": "patient_alert",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def record_review(db: Session, log: Any, *, review_code: str, trigger_pain_score: Optional[int] = None):
    """The (day record, code) review, created or raised. Returns (review, new_information)."""
    from app.models.daily_log import DailyLogReview

    def existing():
        return (
            db.query(DailyLogReview)
            .filter(DailyLogReview.daily_log_id == log.id, DailyLogReview.review_code == review_code)
            .with_for_update()
            .first()
        )

    review = existing()
    if review is None:
        try:
            with db.begin_nested():
                review = DailyLogReview(
                    daily_log_id=log.id,
                    patient_id=log.patient_id,
                    review_code=review_code,
                    trigger_pain_score=trigger_pain_score,
                    triggered_at=_now(),
                )
                db.add(review)
                db.flush()
            return review, True
        except IntegrityError:
            review = existing()  # a concurrent check-in created it first
    if trigger_pain_score is not None and (
        review.trigger_pain_score is None or trigger_pain_score > review.trigger_pain_score
    ):
        review.trigger_pain_score = trigger_pain_score
        review.triggered_at = _now()
        return review, True
    return review, False


def notice_outcome(result: Any) -> tuple[str, Optional[str]]:
    """The notice outcome a router result states (status, channel)."""
    if not isinstance(result, dict):
        return FAILED, None
    attempted = result.get("channels_attempted") or []
    written = list(result.get("_pending_db_channels") or []) + list(result.get("channels_succeeded") or [])
    if "dedup_suppressed" in attempted:
        return DEDUPLICATED, "inbox"
    if any(not str(e).startswith("caregiver:") for e in result.get("errors") or []):
        return FAILED, None
    if "tier_disabled" in attempted:
        return MUTED, None
    if "db_notification" in written or "coalesce_queued" in written:
        return (PERSISTED_PUSH_MUTED if "push_muted" in attempted else PERSISTED), "inbox"
    return NOT_DISPATCHED, None


def _mark(review: Any, status: str, channel: Optional[str], at: datetime) -> None:
    review.notice_status = status
    review.notice_channel = channel
    review.notice_recorded_at = at


def _same_instant(a: Optional[datetime], b: datetime) -> bool:
    if a is None:
        return False
    if a.tzinfo is not None:
        a = a.astimezone(timezone.utc).replace(tzinfo=None)
    return a == b.astimezone(timezone.utc).replace(tzinfo=None)


def _reread(db: Session, log: Any, review_code: str):
    from app.models.daily_log import DailyLogReview

    return (
        db.query(DailyLogReview)
        .filter(DailyLogReview.daily_log_id == log.id, DailyLogReview.review_code == review_code)
        .populate_existing()
        .first()
    )


def raise_review(
    db: Session,
    log: Any,
    *,
    review_code: str,
    trigger_pain_score: Optional[int] = None,
    dispatch: Callable[[Any], tuple[str, Optional[str]]],
    explicit_report: bool = False,
) -> None:
    """Record the review and, for new information only, its notice; commit once.

    `explicit_report`: the patient explicitly reported a concern; every such
    report is new information (its own free-text content) and is dispatched.

    `dispatch(review)` stages the notice in the current transaction and returns
    its outcome. The review, its outcome and the notice commit together.

    A commit that raises is ambiguous (the server may have committed and the
    answer been lost). The outcome is then decided only by re-reading: if this
    attempt's record is there, the commit landed and nothing is rewritten; if it
    is not, neither the review update nor the notice exists (one transaction)
    and the review is recorded with outcome FAILED. If the re-read itself fails
    the outcome stays unrecorded -- never FAILED, never PERSISTED -- and is
    logged as unknown for operations.
    """
    review, new_information = record_review(
        db, log, review_code=review_code, trigger_pain_score=trigger_pain_score
    )
    if not log.alert_triggered:
        log.alert_triggered = True
        log.alert_type = review_code
    attempt_at = _now()
    dispatched = new_information or explicit_report
    if dispatched:
        try:
            status, channel = dispatch(review)
        except Exception:
            logger.exception("check-in review notice dispatch failed")
            status, channel = FAILED, None
        _mark(review, status, channel, attempt_at)
        if status != PERSISTED and status != PERSISTED_PUSH_MUTED and status != DEDUPLICATED:
            # A review the care team may not have: surfaced to operations, and
            # recorded so every read reports it as not sent.
            logger.error(
                "check-in review notice not delivered: patient=%s log=%s code=%s outcome=%s",
                log.patient_id, log.id, review_code, status,
            )
    try:
        db.commit()
        return
    except Exception:
        logger.exception("check-in review commit raised; deciding its outcome by re-read")
        db.rollback()
    try:
        current = _reread(db, log, review_code)
    except Exception:
        logger.error(
            "check-in review commit outcome UNKNOWN (re-read failed): patient=%s log=%s code=%s",
            log.patient_id, log.id, review_code,
        )
        return
    if dispatched and current is not None and _same_instant(current.notice_recorded_at, attempt_at):
        logger.warning("check-in review commit landed despite the error (verified by re-read)")
        return
    if not dispatched and current is not None:
        return  # the review exists; this attempt changed no notice
    review, _ = record_review(db, log, review_code=review_code, trigger_pain_score=trigger_pain_score)
    if not log.alert_triggered:
        log.alert_triggered = True
        log.alert_type = review_code
    if dispatched:
        _mark(review, FAILED, None, attempt_at)
        logger.error(
            "check-in review notice not delivered (commit failed): patient=%s log=%s code=%s",
            log.patient_id, log.id, review_code,
        )
    db.commit()


def router_dispatch(
    db: Session,
    *,
    patient: Any,
    pain_score: Optional[int],
    detail: str = "",
    dedup_ref_key: Optional[str] = None,
    pushes: Optional[list] = None,
):
    """A `dispatch` that sends the review's notice through the notification router.

    `dedup_ref_key` replaces the review-identity key, for a notice whose every
    occurrence is new information (an SOS press).

    `pushes`: when given, each notice's push is prepared in the same transaction
    and its (notification id, recipient) appended here; the caller delivers them
    after its commit (`deliver_prepared_pushes`), as `notify_async` does.
    """

    def send(review: Any) -> tuple[str, Optional[str]]:
        from app.models.doctor_patient import DoctorPatient, active_assignment_filter
        from app.services.notification_router import NotificationEvent, UnifiedNotificationRouter, notify

        event = _EVENT_FOR_CODE.get(review.review_code, "checkin_review")
        name = getattr(patient, "first_name", "") or f"#{patient.id}"
        concern = review.review_code == "patient_reported_concern"
        if event == "patient_alert":
            kind = "patient_concern" if concern else "deterioration"
            params = {"patient_id": patient.id, "patient_name": name, "kind": kind,
                      "detail": detail.strip().rstrip(".")}  # the template adds the period
            severity = "critical"
        else:
            params = {"patient_id": patient.id, "patient_name": name, "review": review.review_code,
                      "pain_score": pain_score if pain_score is not None else "—"}
            severity = "high"
        # The router's doctor target resolves ONE assigned doctor; a patient's
        # own concern goes to every actively assigned doctor (D2).
        doctors = [None]
        if concern:
            doctors = [
                rel.doctor_id
                for rel in db.query(DoctorPatient).filter(
                    active_assignment_filter(patient_id=patient.id, clinic_id=patient.clinic_id)
                )
            ]
        outcomes = []
        for doctor_id in doctors:
            event_fields = dict(
                patient_id=patient.id,
                doctor_user_id=doctor_id,
                template_key=event,
                template_params=params,
                severity=severity,
                reference_type="daily_log_review",
                reference_id=review.id,
                # Identity, not time: the review and the value that triggered it.
                dedup_ref_key=dedup_ref_key or f"daily_log_review:{review.id}:{review.trigger_pain_score}",
            )
            if pushes is None:
                result = notify(db, event, own_transaction=False, **event_fields)
            else:
                # `notify()` stages without push preparation; this is its staging
                # with the push prepared, as `notify_async` does.
                result = UnifiedNotificationRouter(db).route_sync(
                    NotificationEvent(event, **event_fields), prepare_push=True, own_transaction=False
                )
                pushes.extend(result.get("_push_notifications") or [])
            outcomes.append(notice_outcome(result))
        persisted = [o for o in outcomes if o[0] in (PERSISTED, PERSISTED_PUSH_MUTED)]
        return (persisted or outcomes or [(NOT_DISPATCHED, None)])[0]

    return send


def stage_clinician_alert_message(
    db: Session,
    *,
    patient_id: int,
    clinic_id: int,
    sender_user_id: int,
    content: str,
    trigger_type: str,
    trigger_id: Optional[int] = None,
) -> bool:
    """Stage an ALERT message to the patient's assigned clinician; False when none."""
    from app.models.doctor_patient import DoctorPatient, active_assignment_filter
    from app.models.message import Message, MessageType

    rel = (
        db.query(DoctorPatient)
        .filter(active_assignment_filter(patient_id=patient_id, clinic_id=clinic_id))
        .first()
    )
    if not rel:
        return False
    db.add(
        Message(
            doctor_patient_id=rel.id,
            sender_role="patient",
            sender_id=sender_user_id,
            message_type=MessageType.ALERT,
            content=content,
            trigger_type=trigger_type,
            trigger_id=trigger_id,
        )
    )
    return True


def message_dispatch(db: Session, *, patient_id, clinic_id, sender_user_id, content, trigger_type):
    """A `dispatch` that sends the review's notice as a clinician ALERT message."""

    def send(review: Any) -> tuple[str, Optional[str]]:
        sent = stage_clinician_alert_message(
            db,
            patient_id=patient_id,
            clinic_id=clinic_id,
            sender_user_id=sender_user_id,
            content=content,
            trigger_type=trigger_type,
            trigger_id=review.daily_log_id,
        )
        return (PERSISTED, "clinician_message") if sent else (NOT_DISPATCHED, None)

    return send


# ── the projection ──


def _notice_flag(status: Optional[str]) -> Optional[bool]:
    if status in _NOTIFIED:
        return True
    if status in _NOT_NOTIFIED:
        return False
    return None


def _project(log: Any, reviews: list) -> dict[str, Any]:
    if reviews:
        items = [
            {
                "review_code": r.review_code,
                "trigger_pain_score": r.trigger_pain_score,
                "triggered_at": r.triggered_at.isoformat() if r.triggered_at else None,
                "care_team_notice": r.notice_status or NOT_RECORDED,
                "clinician_notify": _notice_flag(r.notice_status),
            }
            for r in reviews
        ]
        flags = [item["clinician_notify"] for item in items]
        notified = True if True in flags else (False if all(f is False for f in flags) else None)
        notices = {item["care_team_notice"] for item in items}
        return {
            "action": "clinician_review_required",
            "review_code": items[0]["review_code"],
            "dose_change": "none",
            "care_team_notice": items[0]["care_team_notice"] if len(notices) == 1 else "mixed",
            "clinician_notify": notified,
            "reviews": items,
        }
    legacy_review = bool(log.alert_triggered) or bool(log.something_wrong) or bool(log.flare_type)
    if legacy_review:
        # A day recorded before reviews were: the review is known, its notice
        # outcome never was.
        return {
            "action": "clinician_review_required",
            "review_code": log.alert_type or ("something_wrong" if log.something_wrong else None),
            "dose_change": "none",
            "care_team_notice": NOT_RECORDED,
            "clinician_notify": None,
            "reviews": [],
        }
    return {
        "action": "none",
        "review_code": None,
        "dose_change": "none",
        "care_team_notice": NONE,
        "clinician_notify": False,
        "reviews": [],
    }


def checkin_reviews(db: Session, logs: Iterable[Any]) -> dict[int, dict[str, Any]]:
    """The projection for several day records with one query."""
    from app.models.daily_log import DailyLogReview

    logs = list(logs)
    ids = [log.id for log in logs if log.id is not None]
    by_log: dict[int, list] = {i: [] for i in ids}
    if ids:
        rows = (
            db.query(DailyLogReview)
            .filter(DailyLogReview.daily_log_id.in_(ids))
            .order_by(DailyLogReview.created_at, DailyLogReview.id)
            .all()
        )
        for row in rows:
            by_log[row.daily_log_id].append(row)
    return {log.id: _project(log, by_log.get(log.id, [])) for log in logs}


def checkin_review(db: Session, log: Any) -> dict[str, Any]:
    return checkin_reviews(db, [log])[log.id]
