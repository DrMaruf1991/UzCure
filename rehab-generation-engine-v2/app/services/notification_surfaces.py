"""§18.2 notification surfaces — the backend-authoritative inbox taxonomy.

The audit's finding was that the doctor inbox filtered by PRIORITY pillars
(critical/high/normal) while §18.2 requires eight named SURFACES, and that a
frontend approximating them by enumerating event types would be deciding
clinical grouping client-side — exactly what §18.1 forbids ("no frontend
component should independently decide that a clinical event is urgent").

Surface and priority are orthogonal on purpose:
  - priority answers "how loud", and drives push/quiet-hours/cap;
  - surface answers "which queue", and drives where the doctor looks;
  - actionability answers "must I do something", which §18.3 needs to render
    the "what to do" line and which a P3 reconciliation item has just as much
    as a P1 alert.

This module is the single mapping. `notification_service` stamps `category`
onto every new row from here, and the inbox filter resolves a surface back to
its event types so rows written before v1096 (whose `category` is NULL) are
still grouped correctly.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Set


# ─── Doctor surfaces (§18.2) ────────────────────────────────────────────
DOCTOR_SURFACES = (
    "critical",  # Critical / Escalated
    "needs_action",  # Needs Action
    "review",  # Review Soon
    "messages",  # Messages
    "mdt",  # MDT
    "myhub",  # MyHub
    "financial",  # Financial / Subscription
    "system",  # System
)

# ─── Patient surfaces (§18.2) ───────────────────────────────────────────
PATIENT_SURFACES = (
    "safety",  # Safety / Important
    "treatment",  # Today / Treatment
    "measurements",  # Measurements
    "messages",  # Messages / Care Team
    "appointments",  # Appointments
    "plan_changes",  # Plan Changes
    "mydisease",  # MyDisease
    "system",  # System
)

ACTION_REQUIRED = "action_required"
REVIEW = "review"
INFORMATIONAL = "informational"


# event_type -> (surface, actionability)
#
# Every key in notification_router.ROUTING_RULES appears here, plus the
# patient-only legacy types the doctor inbox filters out. `test_notification
# _surfaces.py` asserts the two stay in sync, so a new routing rule cannot be
# added without also being given a surface.
_EVENT_SURFACE: Dict[str, tuple] = {
    # ── Patient ─────────────────────────────────────────────────────────
    "escalation_suggestion": ("safety", ACTION_REQUIRED),
    "drug_interaction_warning": ("safety", ACTION_REQUIRED),
    "severe_symptom_alert": ("safety", ACTION_REQUIRED),
    "emergency_alert": ("safety", ACTION_REQUIRED),
    "escalation_needed": ("safety", ACTION_REQUIRED),
    "abnormal_vital_alert": ("measurements", REVIEW),
    # The daily self-report (pain / fatigue / mood), not an exercise nudge —
    # "measurements" is where the patient looks for what they need to record.
    "checkin_reminder": ("measurements", ACTION_REQUIRED),
    "plan_delivered": ("plan_changes", ACTION_REQUIRED),
    "plan_revised": ("plan_changes", ACTION_REQUIRED),
    "plan_update": ("plan_changes", INFORMATIONAL),
    "plan_updated_patient": ("plan_changes", ACTION_REQUIRED),
    "plan_reviewed": ("plan_changes", INFORMATIONAL),
    "plan_expiring": ("plan_changes", REVIEW),
    "doctor_message_to_patient": ("messages", REVIEW),
    "teleconsult_booking_response": ("appointments", INFORMATIONAL),
    "teleconsult_reminder_patient": ("appointments", ACTION_REQUIRED),
    "mdt_meeting_cancelled_patient": ("appointments", INFORMATIONAL),
    "doctor_assigned": ("system", INFORMATIONAL),
    "doctor_unassigned": ("system", INFORMATIONAL),
    "medication_added": ("treatment", ACTION_REQUIRED),
    "medication_changed": ("treatment", ACTION_REQUIRED),
    "medication_deactivated": ("treatment", ACTION_REQUIRED),
    "medication_reminder": ("treatment", ACTION_REQUIRED),
    "medication_missed": ("treatment", ACTION_REQUIRED),
    "tomorrow_preview": ("treatment", INFORMATIONAL),
    "task_reminder": ("treatment", ACTION_REQUIRED),
    "task_reminder_with_count": ("treatment", ACTION_REQUIRED),
    "resume_reminder": ("treatment", ACTION_REQUIRED),
    "adherence_nudge": ("treatment", REVIEW),
    "progress_achievement": ("treatment", INFORMATIONAL),
    "adverse_event_acknowledged": ("safety", INFORMATIONAL),
    "education_micro": ("mydisease", INFORMATIONAL),
    "fear_reassurance": ("mydisease", INFORMATIONAL),
    "nutrition_tip": ("mydisease", INFORMATIONAL),
    "contextual_tip": ("mydisease", INFORMATIONAL),
    "motivation_fact": ("mydisease", INFORMATIONAL),
    "general": ("system", INFORMATIONAL),
    # ── Doctor — critical ───────────────────────────────────────────────
    "adverse_event_severe": ("critical", ACTION_REQUIRED),
    "plan_requires_review": ("critical", ACTION_REQUIRED),
    "patient_emergency": ("critical", ACTION_REQUIRED),
    "patient_alert": ("critical", ACTION_REQUIRED),
    "alert": ("critical", ACTION_REQUIRED),
    # ── Doctor — needs action ───────────────────────────────────────────
    "plan_pending_approval": ("needs_action", ACTION_REQUIRED),
    "plan_generation_failed": ("needs_action", REVIEW),
    "generation_daily_budget_reached": ("system", REVIEW),
    "adverse_event": ("needs_action", ACTION_REQUIRED),
    "documentation_incomplete": ("needs_action", ACTION_REQUIRED),
    "medication_interaction": ("needs_action", ACTION_REQUIRED),
    "vitals_missing": ("needs_action", ACTION_REQUIRED),
    "patient_doses_missed": ("needs_action", ACTION_REQUIRED),
    "patient_self_paused": ("needs_action", ACTION_REQUIRED),
    "patient_plan_start_delayed": ("needs_action", ACTION_REQUIRED),
    "patient_readiness_submitted": ("needs_action", REVIEW),
    "patient_teach_back_misunderstood": ("needs_action", REVIEW),
    "teleconsult_reminder_doctor": ("needs_action", ACTION_REQUIRED),
    "teleconsult_change": ("needs_action", REVIEW),
    # ── Doctor — review soon ────────────────────────────────────────────
    "vitals_submitted": ("review", REVIEW),
    "symptom_submitted": ("review", REVIEW),
    "checkin_review": ("needs_action", REVIEW),
    "follow_up_reminder": ("review", REVIEW),
    "outcome_no_improvement": ("review", REVIEW),
    "adherence_summary": ("review", REVIEW),
    "patient_exercises_missed": ("review", REVIEW),
    "patient_self_resumed": ("review", INFORMATIONAL),
    # Summaries of queued review-tier events, written by notification_jobs
    # (tier-2 coalesce flush and the morning / midday / evening digests).
    "tier2_digest": ("review", INFORMATIONAL),
    "digest_morning": ("review", INFORMATIONAL),
    "digest_midday": ("review", INFORMATIONAL),
    "digest_evening": ("review", INFORMATIONAL),
    # ── Doctor — messages ───────────────────────────────────────────────
    "doctor_message": ("messages", REVIEW),
    # ── Doctor — MDT ────────────────────────────────────────────────────
    "mdt_meeting_starting": ("mdt", ACTION_REQUIRED),
    "mdt_invitation": ("mdt", ACTION_REQUIRED),
    "mdt_meeting_change": ("mdt", INFORMATIONAL),
    "mdt_activity": ("mdt", INFORMATIONAL),
    # Written directly by app/api/endpoints/mdt_coordination.py (not routed).
    "mdt_case_session": ("mdt", ACTION_REQUIRED),
    "mdt_access_request": ("mdt", ACTION_REQUIRED),
    # ── Doctor — MyHub ──────────────────────────────────────────────────
    "eb_update": ("myhub", INFORMATIONAL),
    "eb_urgent": ("myhub", REVIEW),
    "eb_digest": ("myhub", INFORMATIONAL),
    "doctor_news": ("myhub", INFORMATIONAL),
    "doctor_clinical_case": ("myhub", INFORMATIONAL),
    "doctor_cme": ("myhub", INFORMATIONAL),
    # ── Doctor — escalation (§18.9) ─────────────────────────────────────
    # Lands on `critical`, not on a surface of its own. A re-routed red flag
    # is the same clinical problem as the original; giving it its own queue
    # would mean the second clinician has to know to look somewhere the first
    # one did not.
    "escalation_unacknowledged": ("critical", ACTION_REQUIRED),
    # ── Doctor — financial (§16) ────────────────────────────────────────
    # §16 requires money stay "visually separated from clinical alerts", which
    # is only enforceable if the separation is decided here rather than by the
    # frontend. None of these is ACTION_REQUIRED except reconciliation: being
    # told you earned something is not a task, and §22.14 forbids routine
    # content outranking clinical safety.
    "finance_subscription_attributed": ("financial", INFORMATIONAL),
    "finance_share_earned": ("financial", INFORMATIONAL),
    "finance_share_payable": ("financial", INFORMATIONAL),
    "finance_payment_completed": ("financial", INFORMATIONAL),
    "finance_adjustment_reversal": ("financial", REVIEW),
    "finance_reconciliation_required": ("financial", ACTION_REQUIRED),
    "finance_subscription_expiring": ("financial", REVIEW),
}


def surface_for_event(event_type: Optional[str]) -> Optional[str]:
    """The §18.2 surface an event belongs to, or None if unmapped."""
    if not event_type:
        return None
    entry = _EVENT_SURFACE.get(event_type)
    return entry[0] if entry else None


def actionability_for_event(event_type: Optional[str]) -> Optional[str]:
    if not event_type:
        return None
    entry = _EVENT_SURFACE.get(event_type)
    return entry[1] if entry else None


def event_types_for_surface(surface: str) -> Set[str]:
    """Every event type on a surface.

    The inbox filter needs this because rows written before v1096 have a NULL
    `category`; matching on event type as well as category keeps history in
    the right queue instead of stranding it in an "uncategorised" bucket.
    """
    return {evt for evt, (surf, _act) in _EVENT_SURFACE.items() if surf == surface}


def doctor_surface_counts_skeleton() -> Dict[str, int]:
    return {s: 0 for s in DOCTOR_SURFACES}


# ─── Deep links (§13, §22.17) ───────────────────────────────────────────
#
# Backend-authoritative CTA target. Previously the row carried only
# `reference_type` + `reference_id` and the frontend held its own
# reference->route table, which made §22.17 ("deep links always open the
# correct patient/task/context") untestable server-side. These paths are the
# contract; the client resolves them against its own router base.
_REFERENCE_ROUTES: Dict[str, str] = {
    "rehab_plan": "/plans/{id}",
    "plan_job": "/plans/jobs/{id}",
    "patient": "/patients/{id}",
    "doctor_patient": "/patients/{id}",
    "message": "/messages/{id}",
    "teleconsult_session": "/teleconsult/{id}",
    "mdt_meeting": "/mdt/meetings/{id}",
    "mdt_case_session": "/mdt/sessions/{id}",
    "mdt_team": "/mdt/teams/{id}",
    "mdt_note": "/mdt/notes/{id}",
    "mdt_chat_message": "/mdt/chat/{id}",
    "mdt_access_request": "/mdt/access-requests/{id}",
    "patient_medication": "/medications/{id}",
    "patient_vital_sign": "/monitoring/vitals/{id}",
    "adverse_event": "/monitoring/adverse-events/{id}",
    "daily_log": "/monitoring/logs/{id}",
    # §16 earnings. The ledger row is the auditable artefact a financial
    # notification is *about*, so the CTA lands on it rather than on the
    # earnings summary — "clear explanation of how each amount was
    # calculated" is a per-row question.
    "doctor_reward_ledger": "/earnings/ledger/{id}",
    "doctor_reward_period": "/earnings/periods/{id}",
    # §18.9. An escalated alert points back at the notification that went
    # unacknowledged, so the second clinician opens the original clinical
    # context and not a fresh, contextless copy of it.
    "notification": "/notifications/{id}",
}


def build_deep_link(
    reference_type: Optional[str],
    reference_id: Optional[int],
    patient_id: Optional[int] = None,
    *,
    reference_key: Optional[str] = None,
) -> Optional[str]:
    """Resolve a reference pair to a route.

    Falls back to the patient record when the reference is unmapped but a
    patient is known — landing on the right patient is materially better
    than landing nowhere, and §12 requires the link resolve to *some* correct
    context rather than dead-ending.
    """
    reference = reference_id or reference_key
    if reference_type and reference:
        template = _REFERENCE_ROUTES.get(reference_type)
        if template:
            return template.format(id=reference)
    if patient_id:
        return f"/patients/{patient_id}"
    return None


def known_event_types() -> List[str]:
    return sorted(_EVENT_SURFACE)
