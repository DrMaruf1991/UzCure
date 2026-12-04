"""Smart patient-notification tier classification + push-gating invariants.

The router writes an in-app Notification row for every patient event; the
device push is gated by tier. These tests lock the tier contract so a future
rule edit can't silently downgrade a safety alert or start pushing T4 spam.
"""
from app.services.notification_router import (
    ROUTING_RULES,
    UnifiedNotificationRouter,
)

_T1_CRITICAL = ["drug_interaction_warning", "escalation_suggestion"]
_T2_HIGH = [
    "plan_delivered", "plan_revised", "plan_update", "plan_expiring",
    "doctor_message_to_patient", "teleconsult_booking_response",
    "teleconsult_reminder_patient", "doctor_assigned",
    "medication_added", "medication_changed", "medication_deactivated",
]
_T3_ROUTINE = ["task_reminder", "medication_reminder", "adherence_nudge"]
_T4_INFO = [
    "education_micro", "fear_reassurance", "progress_achievement",
    "nutrition_tip", "contextual_tip",
]


def test_t1_safety_events_are_critical():
    for k in _T1_CRITICAL:
        assert ROUTING_RULES[k]["priority"] == "critical", k
        assert ROUTING_RULES[k].get("push") is True, k


def test_t2_important_events_are_high():
    for k in _T2_HIGH:
        assert ROUTING_RULES[k]["priority"] == "high", k
        assert ROUTING_RULES[k].get("push") is True, k


def test_t3_routine_events_have_dedup_window():
    for k in _T3_ROUTINE:
        assert ROUTING_RULES[k].get("dedup_minutes"), k
        assert ROUTING_RULES[k]["priority"] == "normal", k


def test_t4_info_events_are_in_app_only():
    # push:False keeps the in-app row but skips the device push (anti-flood).
    for k in _T4_INFO:
        assert ROUTING_RULES[k].get("push") is False, k


def test_teleconsult_reminder_patient_not_shadowed():
    # Was duplicated in the doctor block (dict last-wins would drop the
    # patient dedup window). Resolved value must be the patient tier.
    r = ROUTING_RULES["teleconsult_reminder_patient"]
    assert r["target"] == "patient"
    assert r["priority"] == "high"
    assert r.get("dedup_minutes") == 30


def test_critical_bypasses_daily_cap():
    # Critical returns before any DB access — safe with db=None.
    r = UnifiedNotificationRouter(db=None)
    assert r._daily_push_cap_exceeded(1, "critical") is False
    assert r._daily_push_cap_exceeded(1, "critical", prefs=None) is False


# ── S2: missing-event coverage ──────────────────────────────────────────
_S2_PATIENT_HIGH = ["abnormal_vital_alert", "severe_symptom_alert"]


def test_s2_abnormal_signals_are_high_not_critical():
    # A single self-measured reading may be noise — must NOT bypass quiet
    # hours. High (respects quiet) is correct; critical would wake the patient.
    for k in _S2_PATIENT_HIGH:
        r = ROUTING_RULES[k]
        assert r["target"] == "patient", k
        assert r["priority"] == "high", k
        assert r.get("push") is True, k


def test_s2_doctor_unassigned_is_low_priority_patient():
    r = ROUTING_RULES["doctor_unassigned"]
    assert r["target"] == "patient"
    assert r["priority"] == "normal"


def test_s2_patient_self_service_routes_to_doctor():
    paused = ROUTING_RULES["patient_self_paused"]
    assert paused["target"] == "doctor"
    assert paused["tier"] == 2  # pain-flare pause surfaces promptly
    resumed = ROUTING_RULES["patient_self_resumed"]
    assert resumed["target"] == "doctor"
    assert resumed["tier"] == 3  # lower urgency → digest


def test_s2_sync_events_have_no_dedup_window():
    # route_sync's dedup guard suppresses the in-app ROW (not just the push),
    # so any endpoint-fired (sync) event must not declare dedup_minutes or the
    # patient could silently lose a notification.
    sync_events = _S2_PATIENT_HIGH + [
        "doctor_unassigned", "plan_update", "medication_changed",
        "teleconsult_booking_response",
    ]
    for k in sync_events:
        assert "dedup_minutes" not in ROUTING_RULES[k], k
