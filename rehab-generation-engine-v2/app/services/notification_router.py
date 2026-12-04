# AUDIT-FIX-V5: tier-based router (SMS/Telegram removed)
"""
Unified Notification Router — tier policy.

Doctor notifications follow 4 tiers:
  - Tier 1 (critical):   push + in_app + alert immediately, bypass quiet hours
  - Tier 2 (important):  enqueued into coalesce queue (flush every 5 min / batch≥3)
  - Tier 3 (info):       enqueued into digest queue, flushed at morning + evening slots
  - Tier 4 (content):    same digest path as tier 3, separate mutes

Patient events keep the legacy single-channel push behavior (used by reminders).

Notification SQL failures are isolated from caller business writes. A failure
to commit the caller business transaction propagates to its owner for recovery.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from sqlalchemy.orm import Session

# Quiet-hours preferences are recorded in patient-local clock; container
# clock is UTC. The zone is now per-recipient data (users.timezone_name),
# resolved through time_policy — see _patient_push_allowed. The former
# module-level Asia/Tashkent constant survives as time_policy.DEFAULT_TIMEZONE
# for users whose zone is unset.
from app.services.time_policy import in_quiet_hours, user_zone
from app.services.escalation_policy import ack_deadline_for
from app.services.notification_surfaces import (
    actionability_for_event,
    build_deep_link,
    surface_for_event,
)

from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.notification import (
    Notification,
    NotificationCoalesceQueue,
    NotificationDedupKey,
    NotificationDigestQueue,
    NotificationPreference,
)
from app.models.patient import Patient
from app.core.db_thread import db_in_thread
from app.services.notification_delivery_scope import recipient_delivery_scope

logger = logging.getLogger(__name__)


class NotificationEvent:
    """Canonical notification event that the router processes.

    Template-driven emitters pass `template_key` (+ optional
    `template_params`); legacy emitters pass `title`/`body` literals.
    Both modes coexist while we migrate call sites.
    """

    def __init__(
        self,
        event_type: str,
        patient_id: Optional[int] = None,
        doctor_user_id: Optional[int] = None,
        title: str = "",
        body: str = "",
        severity: str = "normal",
        reference_type: Optional[str] = None,
        reference_id: Optional[int] = None,
        channels: Optional[List[str]] = None,
        metadata: Optional[Dict[str, Any]] = None,
        dedup_ref_key: Optional[str] = None,
        template_key: Optional[str] = None,
        template_params: Optional[Dict[str, Any]] = None,
        reference_key: Optional[str] = None,
    ):
        self.event_type = event_type
        self.patient_id = patient_id
        self.doctor_user_id = doctor_user_id
        self.title = title
        self.body = body
        self.severity = severity
        self.reference_type = reference_type
        self.reference_id = reference_id
        self.channels = channels or ["auto"]
        self.metadata = metadata or {}
        self.dedup_ref_key = dedup_ref_key
        self.template_key = template_key
        # W6-3: the event, and everything stored from it (notification rows, the
        # coalesce and digest queues), carries the patient by id, never by name.
        from app.services.notification_identity import structural

        # The routing patient stays exactly what the caller said; a reader finds
        # the patient from the row's patient_id or these params' patient_id.
        self.template_params, _ = structural(template_params, patient_id)
        # A non-integer reference (a generation job's UUID): reference_id is an
        # Integer column, so the deep link carries it instead (DC-5).
        self.reference_key = reference_key
        self.created_at = datetime.now(timezone.utc)


# ─── Tier-based routing rules ─────────────────────────────────────────
# Doctor events carry a `tier` (1–4). Patient events omit `tier` and
# follow the legacy single-channel path.
#
# Tier 1: immediate push + in_app + alert, bypass quiet hours
# Tier 2: enqueue → coalesce dispatcher (every 5 min, ≥3 events or >15 min old)
# Tier 3: enqueue → digest dispatcher (morning + evening slots)
# Tier 4: same as tier 3, content category (news / EB / CME / cases)
#
# `dedup_minutes`: rolling window during which a duplicate (event_type +
# dedup_ref_key) is dropped silently.
# `mute_key`: NotificationPreference column that mutes this event when True.
# `ack_timeout_minutes`: §18.9 escalation arm. Present ONLY on tier-1 events
# that are genuine CLINICAL escalations. Its absence on a rule is a decision,
# not an omission: `mdt_meeting_starting` and `teleconsult_reminder_doctor`
# are tier-1 because they are time-critical, but a doctor who does not tap a
# calendar reminder has not failed to act on a red flag, and paging a second
# clinician for it would be alarm fatigue manufactured by the alerting system.
# The windows differ per condition because §18.9 forbids one universal
# timeout — an emergency and a plan-safety review are not the same wait.
ROUTING_RULES: Dict[str, Dict[str, Any]] = {
    # ── Patient — smart tiers ──────────────────────────────────────────
    # A Notification row is ALWAYS written for target=patient (in-app list +
    # bell). `push` gates the device push only; tier behaviour:
    #   T1 critical  → push always (bypass quiet hours + daily cap)
    #   T2 high      → push immediate (respect quiet hours, count to cap)
    #   T3 normal+dedup → routine recurring; push deduped + capped + quiet
    #   T4 push:False → in-app only (feed/bell), no device push
    # T1 — critical (safety): bypass cap + quiet hours
    "escalation_suggestion": {
        "target": "patient",
        "push": True,
        "in_app": True,
        "caregiver": True,
        "priority": "critical",
    },
    "drug_interaction_warning": {
        "target": "patient",
        "push": True,
        "in_app": True,
        "caregiver": True,
        "priority": "critical",
    },
    # T2 — high (important): push immediate, quiet-hours respected, counts to cap
    # Self-measured vital / symptom outside the normal band: tell the patient
    # their reading was flagged + shared with the doctor. HIGH not critical —
    # a single self-reading may be measurement noise; only true emergencies
    # (escalation_suggestion) bypass quiet hours.
    "abnormal_vital_alert": {"target": "patient", "push": True, "priority": "high"},
    "severe_symptom_alert": {"target": "patient", "push": True, "priority": "high"},
    "plan_delivered": {"target": "patient", "push": True, "priority": "high"},
    "plan_revised": {"target": "patient", "push": True, "priority": "high"},
    "plan_update": {"target": "patient", "push": True, "priority": "high"},
    "plan_expiring": {"target": "patient", "push": True, "priority": "high"},
    "doctor_message_to_patient": {"target": "patient", "push": True, "priority": "high"},
    "teleconsult_booking_response": {"target": "patient", "push": True, "priority": "high"},
    "teleconsult_reminder_patient": {
        "target": "patient",
        "push": True,
        "priority": "high",
        "dedup_minutes": 30,
    },
    "doctor_assigned": {"target": "patient", "push": True, "priority": "high"},
    "medication_added": {"target": "patient", "push": True, "priority": "high"},
    "medication_changed": {"target": "patient", "push": True, "priority": "high"},
    "medication_deactivated": {"target": "patient", "push": True, "priority": "high"},
    # Care-team change — informational, not urgent: surfaced in-app + push but
    # never bypasses quiet hours / cap.
    "doctor_unassigned": {"target": "patient", "push": True, "priority": "normal"},
    # T3 — normal + dedup (routine recurring): capped, deduped, quiet-respected
    "task_reminder": {
        "target": "patient",
        "push": True,
        "priority": "normal",
        "dedup_minutes": 720,
    },
    # Morning check-in nudge. T3 and not higher: a missed self-report is not a
    # clinical event, and the job already suppresses it once the patient has
    # logged today, so this must never bypass quiet hours. The 12-hour dedup
    # window makes a double scheduler run a no-op.
    "checkin_reminder": {
        "target": "patient",
        "push": True,
        "priority": "normal",
        "dedup_minutes": 720,
    },
    "medication_reminder": {
        "target": "patient",
        "push": True,
        "priority": "normal",
        "dedup_minutes": 30,
    },
    # Dose-slot window closed with no intake logged — gentle nudge. The cron
    # job guards one row per (med, slot, day), so no dedup_minutes here.
    "medication_missed": {
        "target": "patient",
        "push": True,
        "caregiver": True,
        "priority": "normal",
    },
    "adherence_nudge": {
        "target": "patient",
        "push": True,
        "caregiver": True,
        "priority": "normal",
        "dedup_minutes": 1440,
    },
    # T4 — in-app only (info/content): no device push, lives in feed + bell
    "education_micro": {"target": "patient", "push": False, "priority": "normal"},
    "fear_reassurance": {"target": "patient", "push": False, "priority": "normal"},
    "progress_achievement": {"target": "patient", "push": False, "priority": "normal"},
    "nutrition_tip": {"target": "patient", "push": False, "priority": "normal"},
    "contextual_tip": {"target": "patient", "push": False, "priority": "normal"},
    # §6 / §18.5 "previous evening: concise preview of tomorrow's approved
    # plan". T3 recurring: deduped, capped and quiet-hours-respecting, because
    # an evening preview arriving after the patient has gone to bed is worse
    # than none. The 12-hour dedup window makes a double scheduler run a no-op.
    "tomorrow_preview": {
        "target": "patient",
        "push": True,
        "priority": "normal",
        "dedup_minutes": 720,
    },
    "general": {"target": "patient", "push": True, "priority": "normal"},
    # ── Doctor — Tier 1 (critical) ─────────────────────────────────────
    # `vital_sign_alert` collapsed into `patient_alert` (Phase 4).
    "adverse_event_severe": {
        "target": "doctor",
        "tier": 1,
        "push": True,
        "in_app": True,
        "priority": "critical",
        # A severe adverse event is already harm in progress.
        "ack_timeout_minutes": 20,
        "dedup_minutes": 60,
    },
    "plan_requires_review": {
        "target": "doctor",
        "tier": 1,
        "push": True,
        "in_app": True,
        "priority": "critical",
        # A blocked plan is safe while it waits — the patient is not on it.
        "ack_timeout_minutes": 120,
    },
    "patient_emergency": {
        "target": "doctor",
        "tier": 1,
        "push": True,
        "in_app": True,
        "priority": "critical",
        # The shortest window in the system. Nothing outranks this.
        "ack_timeout_minutes": 15,
    },
    # ── Doctor — Tier 2 (important, coalesced) ─────────────────────────
    "plan_pending_approval": {
        "target": "doctor",
        "tier": 2,
        "priority": "high",
        "dedup_minutes": 1440,
    },
    # A generation that stopped (DC-6). No failure event existed, so a
    # failed job, including one after paid calls, notified nobody.
    "plan_generation_failed": {
        "target": "doctor",
        "tier": 2,
        "priority": "high",
        "dedup_minutes": 1440,
    },
    # A clinic's 24-hour generation spend reached its budget (RC-5, owner
    # NEVER-FAIL): the clinic's administrators are told, generation continues.
    # One notice per administrator per clinic per day (dedup key carries the
    # date; the 24-hour window is the backstop).
    "generation_daily_budget_reached": {
        "target": "doctor",
        "tier": 2,
        "priority": "high",
        "dedup_minutes": 1440,
    },
    "vitals_submitted": {
        "target": "doctor",
        "tier": 2,
        "priority": "normal",
        "dedup_minutes": 60,
    },
    "symptom_submitted": {
        "target": "doctor",
        "tier": 2,
        "priority": "normal",
        "dedup_minutes": 60,
    },
    # A clinician review raised from a check-in (RC-029, owner decision 2).
    # `review_item`: the review always reaches the doctor's inbox; a muted tier
    # removes only the push channel. `dedup_identity`: one notice per identity
    # (the caller's `dedup_ref_key`: review row + triggering value, decided by the
    # review owner), checked against the persisted inbox rows, with no time
    # window -- an unchanged review is never re-sent on a timer, new information
    # is a new identity.
    "checkin_review": {
        "target": "doctor",
        "tier": 2,
        "priority": "high",
        "review_item": True,
        "dedup_identity": True,
    },
    # teleconsult_invitation + teleconsult_patient_cancelled collapsed into
    # `teleconsult_change` (Phase 4). adherence_critical → adherence_summary.
    "teleconsult_reminder_doctor": {
        "target": "doctor",
        "tier": 1,
        "push": True,
        "in_app": True,
        "priority": "high",
        "dedup_minutes": 30,
    },
    "doctor_message": {"target": "doctor", "tier": 2, "priority": "normal"},
    "adverse_event": {"target": "doctor", "tier": 2, "priority": "high"},
    # ── Doctor — Tier 3 (info digest) ──────────────────────────────────
    # adherence_alert + clinical_deterioration removed — no caller and
    # adherence_summary covers the clinical workflow.
    "follow_up_reminder": {
        "target": "doctor",
        "tier": 3,
        "category": "expiration",
        "mute_key": "mute_expiration",
        "priority": "normal",
    },
    "documentation_incomplete": {
        "target": "doctor",
        "tier": 3,
        "category": "documentation",
        "mute_key": "mute_documentation",
        "priority": "normal",
    },
    "outcome_no_improvement": {
        "target": "doctor",
        "tier": 3,
        "category": "outcome",
        "priority": "normal",
    },
    "medication_interaction": {
        "target": "doctor",
        "tier": 3,
        "category": "drug_safety",
        "priority": "high",
        "dedup_minutes": 1440,
    },
    # ── Doctor — Tier 4 (content digest) ───────────────────────────────
    "eb_update": {
        "target": "doctor",
        "tier": 4,
        "category": "eb_digest",
        "mute_key": "mute_eb_digest",
        "priority": "normal",
    },
    "eb_urgent": {
        "target": "doctor",
        "tier": 4,
        "category": "eb_digest",
        "mute_key": "mute_eb_digest",
        "priority": "high",
    },
    "doctor_news": {
        "target": "doctor",
        "tier": 4,
        "category": "news",
        "mute_key": "mute_news",
        "priority": "normal",
    },
    "doctor_clinical_case": {
        "target": "doctor",
        "tier": 4,
        "category": "clinical_cases",
        "mute_key": "mute_clinical_cases",
        "priority": "normal",
    },
    "doctor_cme": {"target": "doctor", "tier": 4, "category": "cme", "priority": "normal"},
    # ── Doctor — MDT collaboration ─────────────────────────────────────
    # Tier 1 (critical): meeting about to start — must not miss
    "mdt_meeting_starting": {
        "target": "doctor",
        "tier": 1,
        "push": True,
        "in_app": True,
        "priority": "critical",
        "dedup_minutes": 30,
    },
    # mdt_meeting_created/updated/cancelled collapsed into `mdt_meeting_change`
    # and mdt_chat_message/mdt_note_added into `mdt_activity` (Phase 4).
    "mdt_invitation": {"target": "doctor", "tier": 2, "priority": "high"},
    # ── Doctor — v2 consolidated events ────────────────────────────────
    # New canonical names. Caller sites migrate from the per-action keys
    # above to these. Both coexist while Phase 4 cutover is in flight.
    # `patient_alert` collapses vital_sign_alert + clinical_deterioration
    # (the `kind` template param distinguishes them in the body).
    "patient_alert": {
        "target": "doctor",
        "tier": 1,
        "push": True,
        "in_app": True,
        "priority": "critical",
        # Deterioration/abnormal vital: urgent, but one reading can be noise.
        "ack_timeout_minutes": 30,
        "dedup_minutes": 240,
    },
    # `teleconsult_change` collapses invitation + cancellation. `action`
    # template param disambiguates ("booked"|"cancelled").
    "teleconsult_change": {"target": "doctor", "tier": 2, "priority": "high"},
    # `mdt_meeting_change` collapses created+updated+cancelled.
    "mdt_meeting_change": {"target": "doctor", "tier": 2, "priority": "high"},
    # `mdt_activity` collapses chat_message + note_added.
    "mdt_activity": {"target": "doctor", "tier": 2, "priority": "normal"},
    # `eb_digest` collapses eb_update + eb_urgent — `urgent` flag in
    # template_params maps to priority high vs normal.
    "eb_digest": {
        "target": "doctor",
        "tier": 4,
        "category": "eb_digest",
        "mute_key": "mute_eb_digest",
        "priority": "normal",
    },
    # `adherence_summary` replaces adherence_alert + adherence_critical.
    "adherence_summary": {
        "target": "doctor",
        "tier": 3,
        "category": "adherence",
        "priority": "high",
        # Non-adherence also fans out to the patient's caregiver(s) with alerts
        # enabled — the router creates a CaregiverAlert per linked caregiver.
        "caregiver": True,
    },
    # Patient with an active plan logged no vital-sign reading today — the
    # care team + caregiver are told so a missing daily measurement is chased.
    "vitals_missing": {
        "target": "doctor",
        "tier": 3,
        "category": "adherence",
        "priority": "high",
        "caregiver": True,
    },
    # ── Doctor — patient self-service signals ──────────────────────────
    # Patient paused their own plan: doctor should see it reasonably soon
    # (tier 2 coalesce) — a pain-flare pause must not be buried in a digest.
    # Resume is lower urgency (tier 3 digest). `target=doctor` + `patient_id`
    # resolves the doctor via the active DoctorPatient relationship.
    # Patient missed a full dose slot — surfaced to the doctor as one coalesced
    # nudge per (patient, slot). Tier 2 so many patients batch into a digest.
    "patient_doses_missed": {"target": "doctor", "tier": 2, "priority": "high"},
    # Patient left exercises unfinished — one end-of-day summary per patient.
    "patient_exercises_missed": {"target": "doctor", "tier": 2, "priority": "normal"},
    "patient_self_paused": {"target": "doctor", "tier": 2, "priority": "high"},
    # The patient delayed a delivered plan past the doctor's own
    # delay_approval_threshold_days (POST /plans/{id}/delay). Sent once per plan
    # (rehab_plans.auto_alert_sent is set only when it reached the care team).
    "patient_plan_start_delayed": {"target": "doctor", "tier": 2, "priority": "normal", "dedup_minutes": 60},
    "patient_readiness_submitted": {"target": "doctor", "tier": 2, "priority": "high"},
    # A patient answered a comprehension check wrongly twice (teach_back,
    # v7 section 27): the care team's signal. Unnamed here it fell to the
    # "general" rule, which targets the PATIENT (DPB-11).
    "patient_teach_back_misunderstood": {"target": "doctor", "tier": 2, "priority": "high"},
    "patient_self_resumed": {
        "target": "doctor",
        "tier": 3,
        "category": "outcome",
        "priority": "normal",
    },
    # ── Doctor — §18.9 escalation of an unacknowledged critical alert ──
    # Emitted by escalation_sweeper_job to the SECOND recipient when the
    # first did not acknowledge inside the original event's window. Tier 1
    # and deliberately NOT armed with its own ack_timeout_minutes: the ladder
    # in escalation_policy is two rungs, and a re-escalation of a
    # re-escalation would loop the alert around a small clinic forever.
    # dedup_ref_key is the source notification id, so a sweeper that runs
    # twice cannot page the same person about the same alert twice.
    "escalation_unacknowledged": {
        "target": "doctor",
        "tier": 1,
        "push": True,
        "in_app": True,
        "priority": "critical",
        "dedup_minutes": 60,
    },
    # ── Doctor — §16 financial / subscription ──────────────────────────
    # Money events are lower priority than every patient-care event and live
    # on their own §18.2 surface, so they can never outrank a clinical queue.
    # Tier 3 (digest) is the point: §16 says "do not notify for every internal
    # ledger transition or create repetitive financial notification spam", and
    # a digest slot is structurally incapable of interrupting clinical work.
    # `mute_financial` lets a doctor silence the whole category without
    # touching tier3_enabled, which also carries clinical digests.
    #
    # The one exception is reconciliation: §16 lists it as "reconciliation
    # requires action", and an action the doctor must take to be paid
    # correctly should not wait for the evening digest. Tier 2 (coalesce),
    # never tier 1 — money is never a clinical emergency.
    "finance_subscription_attributed": {
        "target": "doctor",
        "tier": 3,
        "category": "financial",
        "priority": "normal",
        "mute_key": "mute_financial",
        "dedup_minutes": 1440,
    },
    "finance_share_earned": {
        "target": "doctor",
        "tier": 3,
        "category": "financial",
        "priority": "normal",
        "mute_key": "mute_financial",
        "dedup_minutes": 1440,
    },
    "finance_share_payable": {
        "target": "doctor",
        "tier": 3,
        "category": "financial",
        "priority": "normal",
        "mute_key": "mute_financial",
        "dedup_minutes": 1440,
    },
    "finance_payment_completed": {
        "target": "doctor",
        "tier": 3,
        "category": "financial",
        "priority": "normal",
        "mute_key": "mute_financial",
        "dedup_minutes": 1440,
    },
    # A reversal moves money AWAY from the doctor. It stays mutable like the
    # rest of the category (§18.11: financial alerts are an optional control)
    # but is surfaced as `review` actionability so it is never mistaken for
    # routine good news in a digest.
    "finance_adjustment_reversal": {
        "target": "doctor",
        "tier": 3,
        "category": "financial",
        "priority": "high",
        "mute_key": "mute_financial",
        "dedup_minutes": 720,
    },
    "finance_reconciliation_required": {
        "target": "doctor",
        "tier": 2,
        "category": "financial",
        "priority": "high",
        "mute_key": "mute_financial",
        "dedup_minutes": 1440,
    },
    "finance_subscription_expiring": {
        "target": "doctor",
        "tier": 3,
        "category": "financial",
        "priority": "normal",
        "mute_key": "mute_financial",
        "dedup_minutes": 1440,
    },
}


# Events whose Notification row must be written immediately even though the
# push delivery is deferred (tier 2 coalesce, tier 3/4 digest). Without this
# the bell/inbox would not show queued events until the next flush.
_WRITE_IN_APP_TIERS = {2, 3, 4}


# Push delivery cap per doctor per 24h. Critical events bypass. Hardcoded
# for the MVP; promote to NotificationPreference.daily_push_cap once we
# have telemetry on real usage.
_DAILY_PUSH_CAP_DEFAULT = 15


class NotificationWriteError(RuntimeError):
    def __init__(self, result: dict):
        super().__init__("Notification side effects could not be staged")
        self.result = result


class UnifiedNotificationRouter:
    """Tier-aware, savepoint-isolated delivery with explicit commit ownership."""

    def __init__(self, db: Session):
        self.db = db

    async def route(
        self, event: NotificationEvent, *, own_transaction: bool = True
    ) -> Dict[str, Any]:
        # The same database transaction prepares sync and async delivery.
        # Provider calls happen only after the business + notification commit.
        # Staging and that commit run in the threadpool: routes and jobs await
        # this on the event loop.
        result = await db_in_thread(
            lambda: self.route_sync(event, prepare_push=True, own_transaction=own_transaction)
        )
        if not own_transaction:
            return result
        pending = result.pop("_push_notifications", [])
        if pending:
            from app.services.notification_push_delivery import deliver_prepared_pushes

            delivered = await deliver_prepared_pushes(self.db.get_bind(), pending)
            result["channels_succeeded"].extend(delivered["channels_succeeded"])
            result["errors"].extend(delivered["errors"])
        return result

    def stage(self, event: NotificationEvent, *, prepare_push: bool = False) -> Dict[str, Any]:
        """Stage side effects; caller owns commit/rollback and truthful success.

        A savepoint isolates rejected notification writes from already-flushed
        business changes. This operation never commits the caller transaction
        and never contacts an external provider.
        """
        self.db.flush()  # caller changes retain caller identity and ownership
        result = None
        try:
            with self.db.begin_nested():
                result = self._stage_event(event, prepare_push=prepare_push)
                if any(not error.startswith("caregiver:") for error in result["errors"]):
                    raise NotificationWriteError(result)
                self.db.flush()
        except NotificationWriteError as exc:
            result = exc.result
            result["_pending_db_channels"] = []
            result["_push_notifications"] = []
        except Exception as exc:
            result = result or {
                "event_type": event.event_type,
                "channels_attempted": [],
                "channels_succeeded": [],
                "errors": [],
            }
            result["errors"].append(f"notification_write: {type(exc).__name__}")
            result["_pending_db_channels"] = []
            result["_push_notifications"] = []
            logger.exception("Notification staging failed event_type=%s", event.event_type)
        return result

    def route_sync(
        self, event: NotificationEvent, *, prepare_push: bool = False, own_transaction: bool = True
    ) -> Dict[str, Any]:
        result = self.stage(event, prepare_push=prepare_push)
        if not own_transaction:
            return result
        pending = result.pop("_pending_db_channels", [])
        # This is the existing caller-facing commit boundary. A failure here is
        # a BUSINESS persistence failure, not a swallowed optional push error.
        # Leave rollback/retry to the transaction owner. It commits when staging
        # failed too: the savepoint has undone what failed, and skipping the
        # commit left the caller's transaction, and a job's connection, open
        # until its next hop (P2-T18 re-review O2).
        self.db.commit()
        result["channels_succeeded"].extend(pending)
        return result

    def _stage_event(self, event: NotificationEvent, *, prepare_push: bool) -> Dict[str, Any]:
        """Build database-only side effects inside the caller savepoint."""
        result: Dict[str, Any] = {
            "event_type": event.event_type,
            "channels_attempted": [],
            "channels_succeeded": [],
            "errors": [],
        }

        rules = ROUTING_RULES.get(event.event_type, ROUTING_RULES["general"])

        try:
            target_user_id = self._resolve_target_user_id(event, rules)
            with recipient_delivery_scope(self.db, target_user_id):
                from app.services.patient_education_authority import (
                    CLINICAL_EDUCATION_EVENTS, REVIEW_REQUIRED, notification_is_authorized,
                )
                if event.event_type in CLINICAL_EDUCATION_EVENTS:
                    proposed = Notification(user_id=target_user_id, patient_id=event.patient_id,
                        notification_type=event.event_type, reference_type=event.reference_type,
                        reference_id=event.reference_id, title=(event.title or "")[:200],
                        body=event.body or "", template_key=event.template_key)
                    if not notification_is_authorized(self.db, proposed):
                        result["channels_attempted"].append(REVIEW_REQUIRED)
                        return result
                tier = rules.get("tier")

                # Enforce tier toggle + per-category mute (mirrors async path).
                # Tier 1 events bypass entirely — never silence safety alerts.
                push_muted = False
                if target_user_id and tier and tier != 1:
                    prefs = self._get_prefs(target_user_id)
                    if prefs and not self._tier_allowed(prefs, tier, rules):
                        if not rules.get("review_item"):
                            result["channels_attempted"].append("tier_disabled")
                            return result
                        # A clinician-review item is never muted away: the
                        # preference removes the push channel only.
                        push_muted = True
                        result["channels_attempted"].append("push_muted")

                if rules.get("dedup_identity") and target_user_id:
                    if self._is_identity_duplicate(target_user_id, event):
                        result["channels_attempted"].append("dedup_suppressed")
                        return result

                # Dedup guard (also sync-safe).
                if rules.get("dedup_minutes") and target_user_id:
                    if self._is_duplicate(target_user_id, event, rules):
                        result["channels_attempted"].append("dedup_suppressed")
                        return result

                # Persist notifications-table row for any doctor/patient event
                # so the inbox view picks it up even in sync paths.
                # Skip when the tier-2/3/4 doctor path will write the row via
                # _write_doctor_notification — that avoids duplicate inbox rows.
                _skip_inline_write = (
                    rules.get("target") == "doctor" and rules.get("tier") in _WRITE_IN_APP_TIERS
                )
                if target_user_id and not _skip_inline_write:
                    from app.services.notification_identity import stored_params
                    from app.services.notification_templates import render

                    stored_title = event.title or ""
                    stored_body = event.body or ""
                    if event.template_key:
                        stored_title, stored_body = render(
                            event.template_key,
                            "en",
                            stored_params(event.template_params),
                            fallback_title=event.title,
                            fallback_body=event.body,
                        )
                    notif = Notification(
                        user_id=target_user_id,
                        patient_id=event.patient_id,
                        title=(stored_title or "")[:200],
                        body=stored_body,
                        template_key=event.template_key,
                        template_params=event.template_params,
                        notification_type=event.event_type,
                        priority=rules.get("priority", "normal"),
                        reference_type=event.reference_type,
                        reference_id=event.reference_id,
                        status="pending",
                        # ARM THE ACKNOWLEDGEMENT CLOCK HERE TOO.
                        #
                        # `_dispatch_tier1` sets this on the async path, and the
                        # escalation sweeper selects on
                        # `escalation_deadline_at IS NOT NULL AND <= now`
                        # (notification_jobs.py:2072). This sync path had no tier-1
                        # branch at all, so it wrote the row with the field NULL.
                        #
                        # `patient_alert` is the platform's tier-1 clinical alert --
                        # vitals breach, deterioration, critical lab, check-in
                        # safety flag, reported concern -- and ALL SIX of its
                        # emitters call the sync `notify()`. So the escalation
                        # sweeper could select ZERO rows: a critical alert was
                        # written and then waited forever, and the
                        # raised -> acknowledged -> escalated loop could never close
                        # for the events that most need it.
                        #
                        # The clock is a DB field, not a channel. Push genuinely
                        # cannot happen on a sync path, but the deadline can and
                        # must -- and `dedup_key` is stored for the same reason the
                        # async path stores it: so the row carries the identity it
                        # was suppressed or admitted under.
                        dedup_key=self._dedup_ref_key(event),
                        escalation_deadline_at=(
                            ack_deadline_for(rules) if rules.get("tier") == 1 else None
                        ),
                    )
                    if prepare_push:
                        self._prepare_push(notif, event, rules, target_user_id, result)
                    self.db.add(notif)
                    result.setdefault("_pending_db_channels", []).append("db_notification")

                if tier == 2 and target_user_id and push_muted:
                    stored_title, stored_body = self._render_stored(event)
                    self._write_doctor_notification(
                        event, rules, target_user_id, result, stored_title, stored_body,
                        status="pending", delivery_error="push_muted",
                    )
                elif tier == 2 and target_user_id:
                    self._enqueue_tier2(event, rules, target_user_id, result)
                elif tier in (3, 4) and target_user_id:
                    self._enqueue_digest(event, rules, target_user_id, result)

                if prepare_push and rules.get("target") == "patient" and rules.get("in_app"):
                    self._write_in_app(event, rules, target_user_id, result)

                # Record dedup window for any event that opted in.
                if rules.get("dedup_minutes") and target_user_id:
                    self._record_dedup(target_user_id, event, rules)

                if rules.get("caregiver") and event.patient_id:
                    try:
                        if self._send_caregiver_notification(event):
                            result.setdefault("_pending_db_channels", []).append("caregiver")
                    except Exception as exc:
                        result["errors"].append(f"caregiver: {exc}")

                self.db.flush()

        except Exception as exc:
            result["errors"].append(f"router_sync: {exc}")
            logger.error(f"[NotifRouter] Sync error routing {event.event_type}: {exc}")

        result["_push_notifications"] = [
            (row.id, row.user_id) for row in result.pop("_push_rows", []) if row.id is not None
        ]
        return result

    def _prepare_push(self, notif, event, rules, target_user_id, result) -> None:
        """The durable row is the delivery queue; no new broker or semantic stage."""
        from app.services.notification_service import NotificationService
        from app.services.notification_templates import resolve_user_lang
        from app.services.time_policy import user_timezone_name

        prefs = self._get_prefs(target_user_id)
        service = NotificationService(self.db)
        priority = rules.get("priority", "normal")
        reason = None
        if not rules.get("push"):
            reason = "in_app_only"
        elif not prefs or not prefs.push_enabled:
            reason = "push_disabled" if prefs else "no_preferences"
        elif not prefs.push_token:
            reason = "no_push_token"
        elif rules.get("target") == "patient" and not self._patient_push_allowed(
            prefs, event.event_type, rules
        ):
            reason = "prefs_or_quiet"
        elif rules.get("tier") == 1 and not prefs.tier1_enabled:
            reason = "tier1_disabled"
        elif self._daily_push_cap_exceeded(target_user_id, priority, prefs):
            reason = "daily_cap"
        # category / actionability / deep_link are not delivery fields: every row
        # gets them at insert (app/models/notification.py before_insert), including
        # rows staged without push preparation by the sync notify() path.
        notif.locale = resolve_user_lang(self.db, target_user_id)
        notif.timezone_name = user_timezone_name(self.db, target_user_id)
        notif.delivery_attempts = 0
        if reason:
            service._mark_skipped(notif, reason)
            result["channels_attempted"].append(f"push_skipped:{reason}")
        else:
            notif.delivery_state = "queued"
            notif.eligible_at = datetime.now(timezone.utc)
            result["channels_attempted"].append("push")
            # IDs are assigned by the final flush, read below by _stage_event.
            result.setdefault("_push_rows", []).append(notif)

    # ─── Tier 1: immediate push + in_app + alert ────────────────────────
    async def _dispatch_tier1(
        self,
        event: NotificationEvent,
        rules: dict,
        target_user_id: int,
        prefs: Optional[NotificationPreference],
        result: dict,
    ) -> None:
        if prefs and not prefs.tier1_enabled:
            result["channels_attempted"].append("tier1_disabled")
            return

        if rules.get("push"):
            result["channels_attempted"].append("push")
            try:
                from app.services.notification_service import NotificationService

                ns = NotificationService(self.db)
                push_result = await ns.send_notification(
                    user_id=target_user_id,
                    title=event.title,
                    body=event.body,
                    notification_type=event.event_type,
                    priority=rules.get("priority", "critical"),
                    reference_type=event.reference_type,
                    reference_id=event.reference_id,
                    template_key=event.template_key,
                    template_params=event.template_params,
                    patient_id=event.patient_id,
                    dedup_key=self._dedup_ref_key(event),
                    # §18.9: arm the acknowledgement clock at emission, from
                    # THIS event's timeout. Rules without one stay unarmed.
                    escalation_deadline_at=ack_deadline_for(rules),
                    dedup_minutes=rules.get("dedup_minutes"),
                )
                if push_result.get("channels"):
                    result["channels_succeeded"].extend(push_result["channels"])
                result["channels_succeeded"].append("db_notification")
            except Exception as exc:
                result["errors"].append(f"push: {exc}")
                logger.error(f"[NotifRouter] Tier1 push failed for {event.event_type}: {exc}")

        if rules.get("in_app"):
            self._write_in_app(event, rules, target_user_id, result)

    # ─── Tier 2: coalesce queue ─────────────────────────────────────────
    def _enqueue_tier2(self, event, rules, target_user_id, result) -> None:
        try:
            stored_title, stored_body = self._render_stored(event)
            metadata = dict(event.metadata or {})
            if event.template_key:
                metadata["template_key"] = event.template_key
                metadata["template_params"] = event.template_params
            row = NotificationCoalesceQueue(
                user_id=target_user_id,
                event_type=event.event_type,
                title=(stored_title or "")[:200],
                body=stored_body,
                reference_type=event.reference_type,
                reference_id=event.reference_id,
                metadata_json=metadata or None,
            )
            self.db.add(row)
            result.setdefault("_pending_db_channels", []).append("coalesce_queued")

            # Write the Notification row immediately so the in-app bell
            # surfaces the event before the next coalesce flush. Push
            # delivery still happens via the queue cron.
            self._write_doctor_notification(
                event,
                rules,
                target_user_id,
                result,
                stored_title,
                stored_body,
                status="pending",
            )

            if rules.get("in_app"):
                self._write_in_app(event, rules, target_user_id, result)
        except Exception as exc:
            result["errors"].append(f"coalesce_queue: {exc}")
            logger.error(f"[NotifRouter] Coalesce enqueue failed: {exc}")

    # ─── Tier 3 + 4: digest queue ───────────────────────────────────────
    def _enqueue_digest(self, event, rules, target_user_id, result) -> None:
        try:
            stored_title, stored_body = self._render_stored(event)
            metadata = dict(event.metadata or {})
            if event.template_key:
                metadata["template_key"] = event.template_key
                metadata["template_params"] = event.template_params
            row = NotificationDigestQueue(
                user_id=target_user_id,
                tier=rules.get("tier"),
                category=rules.get("category"),
                event_type=event.event_type,
                title=(stored_title or "")[:200],
                body=stored_body,
                reference_type=event.reference_type,
                reference_id=event.reference_id,
                metadata_json=metadata or None,
            )
            self.db.add(row)
            result.setdefault("_pending_db_channels", []).append("digest_queued")

            # Same as tier 2: the bell surfaces the event immediately even
            # though the morning/evening digest will batch the push later.
            self._write_doctor_notification(
                event,
                rules,
                target_user_id,
                result,
                stored_title,
                stored_body,
                status="pending",
            )

        except Exception as exc:
            result["errors"].append(f"digest_queue: {exc}")
            logger.error(f"[NotifRouter] Digest enqueue failed: {exc}")

    # ─── Legacy patient path ────────────────────────────────────────────
    async def _dispatch_legacy(
        self,
        event: NotificationEvent,
        rules: dict,
        target_user_id: Optional[int],
        prefs: Optional[NotificationPreference],
        result: dict,
    ) -> None:
        # A Notification row is ALWAYS written for a resolved patient target so
        # the in-app list + bell show the event regardless of push gating. The
        # device push (FCM/APNS) is gated by tier + quiet hours + daily cap +
        # dedup; the durable in-app record is never suppressed.
        if target_user_id:
            priority = rules.get("priority", "normal")
            push_ok = bool(rules.get("push"))
            skip_reason: Optional[str] = None
            if push_ok and prefs and not self._patient_push_allowed(prefs, event.event_type, rules):
                push_ok, skip_reason = False, "prefs_or_quiet"
            if push_ok and self._is_duplicate(target_user_id, event, rules):
                push_ok, skip_reason = False, "dedup"
            if push_ok and self._daily_push_cap_exceeded(target_user_id, priority, prefs):
                push_ok, skip_reason = False, "daily_cap"

            result["channels_attempted"].append(
                "push" if push_ok else f"push_skipped:{skip_reason or 'in_app_only'}"
            )
            try:
                from app.services.notification_service import NotificationService

                ns = NotificationService(self.db)
                push_result = await ns.send_notification(
                    user_id=target_user_id,
                    title=event.title,
                    body=event.body,
                    notification_type=event.event_type,
                    priority=priority,
                    reference_type=event.reference_type,
                    reference_id=event.reference_id,
                    template_key=event.template_key,
                    template_params=event.template_params,
                    push=push_ok,
                    patient_id=event.patient_id,
                    # v1096: a suppressed push records WHY, so
                    # delivery_state='skipped' + reason can never be read as a
                    # provider outage (§9).
                    skip_reason=skip_reason,
                    dedup_key=self._dedup_ref_key(event),
                    dedup_minutes=rules.get("dedup_minutes"),
                )
                result["channels_succeeded"].append("db_notification")
                if push_ok and push_result.get("channels"):
                    result["channels_succeeded"].extend(push_result["channels"])
            except Exception as exc:
                result["errors"].append(f"push: {exc}")
                logger.error(f"[NotifRouter] Legacy dispatch failed for {event.event_type}: {exc}")

        if rules.get("in_app") and event.patient_id:
            self._write_in_app(event, rules, target_user_id, result)

    # ─── Helpers ────────────────────────────────────────────────────────
    def _get_prefs(self, user_id: int) -> Optional[NotificationPreference]:
        try:
            return (
                self.db.query(NotificationPreference)
                .filter(NotificationPreference.user_id == user_id)
                .first()
            )
        except Exception:
            return None

    def _tier_allowed(self, prefs: NotificationPreference, tier: int, rules: dict) -> bool:
        tier_attr = f"tier{tier}_enabled"
        if not getattr(prefs, tier_attr, True):
            return False
        mute_key = rules.get("mute_key")
        if mute_key and getattr(prefs, mute_key, False):
            return False
        return True

    def _patient_push_allowed(
        self, prefs: NotificationPreference, event_type: str, rules: dict
    ) -> bool:
        # Category toggles. Each tuple is one row of the patient settings
        # screen, and this is the ONLY gate on the patient path (single call
        # site below `_dispatch_patient`), so an event type missing from these
        # tuples is an unmutable notification, not a defaulted one.
        #
        # `doctor_message_to_patient` was absent: the tuple listed
        # `doctor_message`, which is the DOCTOR-side tier-2 rule, so the
        # patient's "doctor messages" toggle silenced nothing it claimed to.
        # `medication_reminder` / `medication_missed` had no toggle at all and
        # got one in v1103 — folding them into `task_reminders` would have made
        # the exercise switch silence dose nudges too.
        if event_type in ("task_reminder", "adherence_nudge") and not prefs.task_reminders:
            return False
        # `is False`, not `not ...`: only an explicit opt-out mutes a dose
        # reminder. A row that is half-built in Python still reads None here
        # (the column default lands at INSERT, not at construction), and a
        # patient must not miss a medication nudge because a preference row was
        # observed mid-flight.
        if (
            event_type in ("medication_reminder", "medication_missed")
            and getattr(prefs, "medication_reminders", None) is False
        ):
            return False
        if (
            event_type in ("plan_update", "doctor_message", "doctor_message_to_patient")
            and not prefs.doctor_messages
        ):
            return False
        # Quiet hours — only critical (T1 safety) events break through; high
        # (T2) now respects the window so only emergencies wake the patient.
        #
        # v1096: evaluated in the RECIPIENT's zone (users.timezone_name) rather
        # than a hardcoded Asia/Tashkent. Existing users are backfilled to that
        # same zone, so this changed no one's window on deploy — it stops the
        # window being wrong the moment a patient exists outside UZ (§7/§22.12).
        # `on_call` (v1113) suspends the window without erasing it. Checked
        # here rather than by clearing the times so tomorrow's window survives
        # tonight's shift.
        if (
            prefs.quiet_hours_start
            and prefs.quiet_hours_end
            and not getattr(prefs, "on_call", False)
            and rules.get("priority") != "critical"
        ):
            zone = user_zone(self.db, prefs.user_id)
            now_time = datetime.now(timezone.utc).astimezone(zone).time()
            if in_quiet_hours(now_time, prefs.quiet_hours_start, prefs.quiet_hours_end):
                return False
        return True

    @staticmethod
    def _dedup_ref_key(event: NotificationEvent) -> str:
        """The dedup identity for an event (§18.8).

        Extracted so the suppression check, the record-on-success write, and
        the copy persisted onto the notification row cannot drift apart —
        they were three copies of this expression.
        """
        # THE PATIENT IS PART OF THE IDENTITY, ALWAYS.
        #
        # This read `f"{ref_type or ''}:{ref_id or ''}" or f"patient:{...}"`.
        # The first f-string is ALWAYS truthy -- with both parts empty it is
        # still the string ":" -- so the patient fallback was unreachable dead
        # code, and every event that carries no reference collapsed to the
        # single key ":".
        #
        # `_is_duplicate` matches on (recipient user_id, event_type, ref_key)
        # and does NOT include the patient. `patient_alert` -- the tier-1
        # clinical alert raised for a vitals breach, deterioration, a critical
        # lab, a check-in safety flag or a reported concern -- passes no
        # reference from any of its six emitters, and carries
        # `dedup_minutes: 240`.
        #
        # So one patient's critical alert suppressed EVERY OTHER PATIENT's
        # critical alert to the same doctor for four hours. A hypoglycaemia at
        # 41 mg/dL was discarded because a different patient had a high blood
        # pressure earlier in the afternoon.
        #
        # Two different patients are never the same event. The patient is now
        # part of the key unconditionally, so reference-based dedup still works
        # WITHIN a patient and can no longer reach across patients. Events with
        # no patient (system/finance) keep their previous grouping.
        if event.dedup_ref_key:
            return event.dedup_ref_key
        reference = (
            f"{event.reference_type or ''}:{event.reference_id or ''}"
            if (event.reference_type or event.reference_id)
            else "-"
        )
        patient_scope = (
            f"patient:{event.patient_id}" if event.patient_id is not None else "patient:-"
        )
        return f"{patient_scope}|{reference}"

    def _is_identity_duplicate(self, user_id: int, event: NotificationEvent) -> bool:
        """An identical notice (same recipient, event type and identity) is already
        persisted in the recipient's inbox. No time window: identity, not age,
        decides. Serialized on the identity so two concurrent first sends cannot
        both pass."""
        ref_key = self._dedup_ref_key(event)
        from app.services.notification_dedup import lock_delivery_key

        lock_delivery_key(self.db, user_id=user_id, event_type=event.event_type, ref_key=ref_key)
        return (
            self.db.query(Notification.id)
            .filter(
                Notification.user_id == user_id,
                Notification.notification_type == event.event_type,
                Notification.dedup_key == ref_key,
            )
            .first()
            is not None
        )

    def _is_duplicate(self, user_id: int, event: NotificationEvent, rules: dict) -> bool:
        dedup_minutes = rules.get("dedup_minutes")
        if not dedup_minutes:
            return False
        ref_key = self._dedup_ref_key(event)
        from app.services.notification_dedup import lock_delivery_key

        lock_delivery_key(self.db, user_id=user_id, event_type=event.event_type, ref_key=ref_key)
        now = datetime.now(timezone.utc)
        existing = (
            self.db.query(NotificationDedupKey)
            .filter(
                NotificationDedupKey.user_id == user_id,
                NotificationDedupKey.event_type == event.event_type,
                NotificationDedupKey.ref_key == ref_key,
                NotificationDedupKey.expires_at > now,
            )
            .first()
        )
        if existing is None:
            return False
        # §18.12 "duplicates suppressed". The drop used to be silent, which
        # meant the one number proving notification burden was LOW could not
        # be produced — we could count what we sent, never what we spared the
        # user. Counted on the key rather than in a metrics sink so it
        # survives a restart and is queryable next to the alert it suppressed.
        # Wrapped because a counter must never be the reason a dedup decision
        # fails: the suppression itself is the clinically important half.
        try:
            existing.suppressed_count = int(existing.suppressed_count or 0) + 1
        except Exception as exc:
            logger.warning(f"[NotifRouter] suppression counter failed for {ref_key}: {exc}")
        return True

    def _record_dedup(self, user_id: int, event: NotificationEvent, rules: dict) -> None:
        dedup_minutes = rules.get("dedup_minutes")
        if not dedup_minutes:
            return
        from app.services.notification_dedup import record_delivery_receipt

        record_delivery_receipt(
            self.db,
            user_id=user_id,
            event_type=event.event_type,
            ref_key=self._dedup_ref_key(event),
            minutes=dedup_minutes,
        )

    def _render_stored_for_caregiver(self, event: NotificationEvent) -> tuple[str, str]:
        """Render the caregiver's copy, addressed to the caregiver.

        medication_missed and adherence_nudge target the patient and fan out to
        that patient's caregivers, so the event carries the patient-addressed
        template ("You haven't logged {drug_name}... Take it if you still can").
        Storing that verbatim on a caregiver's card addresses the wrong reader.

        The registry already keeps per-audience keys (adherence_nudge_patient,
        patient_doses_missed), so a "<key>_caregiver" variant wins where one
        exists and the event's own template is used otherwise. Params are passed
        through unchanged, and the variants declare the same parameter names the
        emitters send, so no token can go unfilled.
        """
        from app.services.notification_identity import stored_params
        from app.services.notification_templates import TEMPLATES, render

        if event.template_key:
            caregiver_key = f"{event.template_key}_caregiver"
            if caregiver_key in TEMPLATES:
                return render(
                    caregiver_key,
                    "en",
                    stored_params(event.template_params),
                    fallback_title=event.title,
                    fallback_body=event.body,
                )
        return self._render_stored(event)

    def _render_stored(self, event: NotificationEvent) -> tuple[str, str]:
        """Render the durable EN fallback (stored on the Notification row).

        Patient + doctor endpoints re-render in the recipient's language at
        read time, so the stored copy never has to match the recipient lang.
        It never names the patient (W6-3).
        """
        from app.services.notification_identity import stored_params
        from app.services.notification_templates import render

        if event.template_key:
            return render(
                event.template_key,
                "en",
                stored_params(event.template_params),
                fallback_title=event.title,
                fallback_body=event.body,
            )
        return event.title or "", event.body or ""

    def _write_doctor_notification(
        self,
        event: NotificationEvent,
        rules: dict,
        target_user_id: int,
        result: dict,
        stored_title: str,
        stored_body: str,
        status: str,
        delivery_error: Optional[str] = None,
    ) -> None:
        """Write a Notification row for a queued doctor event.

        Tier 1 events already write through NotificationService; this path
        is for tier 2/3/4 so the bell surfaces queued events without waiting
        for the next coalesce/digest flush. The row's `status` is the read
        lifecycle (`pending` until read) and its `delivery_state` is `skipped`:
        the push is the batch's own summary row, never this one (DC-7).
        """
        if rules.get("target") != "doctor":
            return
        if rules.get("tier") not in _WRITE_IN_APP_TIERS:
            return
        try:
            notif = Notification(
                user_id=target_user_id,
                patient_id=event.patient_id,
                title=(stored_title or "")[:200],
                body=stored_body or "",
                template_key=event.template_key,
                template_params=event.template_params,
                notification_type=event.event_type,
                priority=rules.get("priority", "normal"),
                reference_type=event.reference_type,
                reference_id=event.reference_id,
                status=status,
                # §18.2 canonical fields. Tier 1 gets these via
                # NotificationService.send_notification; this write path did
                # NOT, so every queued doctor row (tier 2/3/4 — messages, MDT,
                # review, MyHub and now financial) landed with category NULL
                # and was surfaced only by the readers' event-type fallback.
                # That fallback exists for pre-v1096 history, not as the
                # steady state: leaning on it would mean the surface is
                # inferred rather than authoritative, which is the exact thing
                # v1096 set out to fix.
                category=surface_for_event(event.event_type),
                actionability=actionability_for_event(event.event_type),
                deep_link=build_deep_link(
                    event.reference_type,
                    event.reference_id,
                    event.patient_id,
                    reference_key=getattr(event, "reference_key", None),
                ),
                dedup_key=self._dedup_ref_key(event),
                # THIS ROW IS THE INBOX ENTRY, NOT THE PUSH (DC-7). The push for
                # a tier-2/3/4 event is the coalesce/digest batch, which sends
                # its own summary row and stamps only the queue rows. Left at
                # the model default `delivery_state="queued"` with no
                # eligible_at, the push claimer never selected it and nothing
                # moved it on: 20/20 live plan_pending_approval rows read as
                # undelivered pushes. It is a deliberate non-send on this row.
                delivery_state="skipped",
                delivery_channel="in_app",
                delivery_error=delivery_error
                or ("coalesced" if rules.get("tier") == 2 else "digest"),
            )
            self.db.add(notif)
            result.setdefault("_pending_db_channels", []).append("db_notification")
        except Exception as exc:
            result["errors"].append(f"db_notification: {exc}")
            logger.error(f"[NotifRouter] Doctor notification write failed: {exc}")

    def _daily_push_cap_exceeded(
        self, user_id: int, priority: str, prefs: Optional[NotificationPreference] = None
    ) -> bool:
        """Cap non-critical pushes per 24h (per-user `daily_push_cap`, else
        `_DAILY_PUSH_CAP_DEFAULT`).

        Critical events bypass the cap — a missed emergency alert is a
        patient-safety regression we will not trade for inbox cleanliness.
        """
        if priority == "critical":
            return False
        cap = getattr(prefs, "daily_push_cap", None) or _DAILY_PUSH_CAP_DEFAULT
        cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
        try:
            count = (
                self.db.query(Notification)
                .filter(
                    Notification.user_id == user_id,
                    Notification.sent_at >= cutoff,
                    Notification.status == "sent",
                )
                .count()
            )
        except Exception:
            return False
        return count >= cap

    def _write_in_app(self, event, rules, target_user_id, result) -> None:
        """Write to in-app Message table (only when patient_id present).

        `messages.sender_id` is NOT NULL after v974 chat-parity migration.
        Sender for a system event is the doctor on the active DoctorPatient
        relationship so the message renders as "from doctor" in the chat —
        the trigger_type column carries the underlying event for filtering.
        """
        from app.services.patient_education_authority import CLINICAL_EDUCATION_EVENTS
        # Chat cannot retain a card/review binding or recheck its revocation.
        # Clinical education remains on the reviewed card/inbox surfaces.
        if event.event_type in CLINICAL_EDUCATION_EVENTS:
            return
        # Only patient-facing events belong in the shared chat thread. Doctor
        # events (plan_requires_review, patient_alert, …) surface in the
        # doctor's notification inbox — they must never leak into the patient
        # chat as a system bubble.
        if rules.get("target") != "patient" or not event.patient_id:
            return
        try:
            from app.models.message import Message, MessageType

            # Render the template so the bubble has real text. Template-driven
            # events carry empty title/body until rendered; writing those raw
            # produced blank system bubbles in the chat.
            title, body = self._render_stored(event)
            content = f"{title}: {body}" if title else body
            if not (content and content.strip()):
                return

            rel = (
                self.db.query(DoctorPatient)
                .filter(
                    active_assignment_filter(patient_id=event.patient_id),
                )
                .first()
            )
            if not rel:
                return
            # Skip when sender cannot be resolved — avoids the NOT NULL
            # constraint violation that would roll back the parent tx.
            sender_id = rel.doctor_id or target_user_id
            if not sender_id:
                return
            msg = Message(
                doctor_patient_id=rel.id,
                sender_role="system",
                sender_id=sender_id,
                message_type=MessageType.SYSTEM,
                content=content,
                trigger_type=event.event_type,
            )
            self.db.add(msg)
            result.setdefault("_pending_db_channels", []).append("in_app")
        except Exception as exc:
            result["errors"].append(f"in_app: {exc}")
            logger.error(f"[NotifRouter] In-app failed: {exc}")

    def _resolve_target_user_id(self, event: NotificationEvent, rules: dict) -> Optional[int]:
        if event.doctor_user_id and rules.get("target") == "doctor":
            return event.doctor_user_id
        if event.patient_id and rules.get("target") == "patient":
            patient = self.db.query(Patient).filter(Patient.id == event.patient_id).first()
            if patient and patient.user_id:
                return patient.user_id
        if event.patient_id and rules.get("target") == "doctor":
            rel = (
                self.db.query(DoctorPatient)
                .filter(
                    active_assignment_filter(patient_id=event.patient_id),
                )
                .first()
            )
            if rel and rel.doctor_id:
                return rel.doctor_id
        return event.doctor_user_id

    def _map_severity(self, severity: str) -> str:
        return {
            "critical": "critical",
            "high": "high",
            "normal": "medium",
            "low": "low",
        }.get(severity, "medium")

    def _send_caregiver_notification(self, event: NotificationEvent) -> int:
        from app.models.caregiver import CaregiverAlert, CaregiverLink

        caregivers = (
            self.db.query(CaregiverLink)
            .join(Patient, Patient.id == CaregiverLink.patient_id)
            .filter(
                CaregiverLink.patient_id == event.patient_id,
                CaregiverLink.can_receive_alerts == True,  # noqa: E712 (SQL boolean)
                CaregiverLink.is_active == True,  # noqa: E712
                # NOT filtered on caregiver_user_id. A link keeps that column
                # NULL until the caregiver accepts the invite (see
                # models/caregiver.py:28), so requiring it silently dropped
                # every not-yet-accepted caregiver from fan-out -- they stopped
                # receiving alerts entirely, with nothing reporting it.
                # recipient_delivery_scope() is already null-safe (it yields
                # unscoped for None), so the delivery path never needed this.
                Patient.enrollment_status == "active",
            )
            .all()
        )

        # This class documents two emitter modes: template-driven emitters pass
        # template_key, legacy ones pass title/body literals. Only the literals
        # were read here, so every alert from a migrated emitter was stored with
        # an empty title and message. Measured on production: 20 of 20 caregiver
        # alerts returned title "" and message "", and the caregiver's reminders
        # screen rendered twenty identical rows reading "MEDIUM / Needs
        # attention" — severity and nothing else, for medication_missed and
        # adherence_nudge events that had real content in their templates.
        #
        # _render_stored is the same helper the doctor and patient rows already
        # use, so all three recipients now render from one place.
        stored_title, stored_body = self._render_stored_for_caregiver(event)

        written = 0
        failures = []
        for cg in caregivers:
            alert = CaregiverAlert(
                caregiver_link_id=cg.id,
                patient_id=event.patient_id,
                alert_type=event.event_type,
                severity=self._map_severity(event.severity),
                title=(stored_title or "")[:200],
                message=stored_body or "",
            )
            try:
                # A revoked/ineligible sibling or transient write failure must
                # not abort a valid Doctor notification or other caregivers.
                with self.db.begin_nested():
                    with recipient_delivery_scope(self.db, cg.caregiver_user_id):
                        self.db.add(alert)
                written += 1
            except Exception as exc:
                failures.append(type(exc).__name__)
        if failures:
            raise RuntimeError(
                f"Caregiver delivery rejected for {len(failures)} recipient(s): {', '.join(failures)}"
            )
        return written

    def _commit_safely(self, result: dict) -> None:
        pending = result.pop("_pending_db_channels", [])
        try:
            self.db.commit()
            result["channels_succeeded"].extend(pending)
        except Exception as exc:
            self.db.rollback()
            result["errors"].append(f"commit: {exc}")
            logger.error(f"[NotifRouter] Commit failed: {exc}")


# ─── Convenience functions for callers ─────────────────────────────────


def notify(
    db: Session, event_type: str, *, own_transaction: bool = True, **kwargs
) -> Dict[str, Any]:
    router = UnifiedNotificationRouter(db)
    event = NotificationEvent(event_type=event_type, **kwargs)
    return router.route_sync(event, own_transaction=own_transaction)


async def notify_async(
    db: Session, event_type: str, *, own_transaction: bool = True, **kwargs
) -> Dict[str, Any]:
    router = UnifiedNotificationRouter(db)
    event = NotificationEvent(event_type=event_type, **kwargs)
    return await router.route(event, own_transaction=own_transaction)
