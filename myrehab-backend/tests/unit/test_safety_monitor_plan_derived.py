"""Runtime safety is driven by the patient's PLAN threshold, not hardcoded rules.

Locks the mandate remediation: DailyTask.check_red_flags and SafetyMonitor act
only on the plan-derived per-exercise `stop_if_pain_exceeds`. The removed generic
heuristics (fixed +3 pain-delta, difficulty≥4/pain≥6, global pain≥8 / fatigue≥9,
the static RED_FLAGS list) must NOT flag anymore.
"""
from __future__ import annotations

from app.models.daily_task import DailyTask
from app.services.safety_monitor import SafetyMonitor


# ── DailyTask.check_red_flags — pure model method (no DB) ────────────────────

def _task(**kw):
    t = DailyTask()
    for k, v in kw.items():
        setattr(t, k, v)
    return t


def test_flags_only_when_pain_exceeds_plan_threshold():
    flagged, reason = _task(pain_level_after=8, stop_if_pain_exceeds=7).check_red_flags()
    assert flagged is True
    assert "plan threshold" in reason


def test_pain_equal_to_threshold_is_not_flagged():
    flagged, _ = _task(pain_level_after=7, stop_if_pain_exceeds=7).check_red_flags()
    assert flagged is False


def test_removed_pain_delta_heuristic_no_longer_flags():
    # +4 point jump but still under the plan threshold → NOT flagged (old code did).
    flagged, _ = _task(
        pain_level_before=1, pain_level_after=5, stop_if_pain_exceeds=7
    ).check_red_flags()
    assert flagged is False


def test_removed_difficulty_heuristic_no_longer_flags():
    # difficulty 5 + pain 6, under threshold 7 → NOT flagged (old code did).
    flagged, _ = _task(
        pain_level_after=6, difficulty_rating=5, stop_if_pain_exceeds=7
    ).check_red_flags()
    assert flagged is False


def test_low_plan_threshold_flags_a_moderate_pain():
    # Patient-specific: a post-op plan sets stop=3, so pain 4 IS a flag —
    # exactly what a hardcoded global "8/10" bar would have missed.
    flagged, _ = _task(pain_level_after=4, stop_if_pain_exceeds=3).check_red_flags()
    assert flagged is True


# ── SafetyMonitor.check_exercise_safety — plan-derived threshold ─────────────

class _Chain:
    def __init__(self, val):
        self._val = val

    def join(self, *a, **k):
        return self

    def filter(self, *a, **k):
        return self

    def scalar(self):
        return self._val


class _FakeDB:
    """Returns a fixed scalar for the plan-threshold min() query."""

    def __init__(self, threshold):
        self._threshold = threshold

    def query(self, *a, **k):
        return _Chain(self._threshold)


def test_check_exercise_safety_uses_plan_threshold():
    mon = SafetyMonitor(_FakeDB(threshold=4))  # plan min stop_if_pain_exceeds = 4
    unsafe = mon.check_exercise_safety(1, pain_level=5, fatigue_level=9, exercise_type="x")
    assert unsafe["safe_to_continue"] is False
    assert "notify_doctor" in unsafe["actions"]

    safe = mon.check_exercise_safety(1, pain_level=4, fatigue_level=9, exercise_type="x")
    assert safe["safe_to_continue"] is True  # fatigue 9 no longer trips a hardcoded bar


def test_check_exercise_safety_without_a_plan_threshold_is_unassessed_not_safe():
    mon = SafetyMonitor(_FakeDB(threshold=None))  # no recorded patient-specific threshold
    res = mon.check_exercise_safety(1, pain_level=10, fatigue_level=10, exercise_type="x")
    # Nothing to judge the score against: never "safe", always clinician review.
    assert res["safe_to_continue"] is None
    assert res["assessment_status"] == "UNASSESSED"
    assert res["escalate"] is True


def test_baseline_override_wins_over_plan():
    mon = SafetyMonitor(_FakeDB(threshold=8))
    res = mon.check_exercise_safety(
        1, pain_level=5, fatigue_level=0, exercise_type="x",
        baseline_thresholds={"max_pain_tolerance": 4},
    )
    assert res["safe_to_continue"] is False  # clinician override 4 < plan 8


# ── analyze_pain_trend — producer/consumer escalation contract ───────────────
# Regression guard for a silent fail-open: the check-in endpoint gated its
# doctor notification on `trend == "worsening"`, but analyze_pain_trend never
# emits that string — its escalation state is trend == "concerning" with
# escalate=True. That mismatch left the branch dead, so a sustained run of pain
# above the patient's plan threshold never raised the check-in alert. These
# lock the real contract the endpoint now consumes.

def test_analyze_pain_trend_requires_clinician_window_and_rule():
    res = SafetyMonitor(_FakeDB(threshold=5)).analyze_pain_trend(1, days=7)

    assert res == {
        "trend": "clinician_config_required",
        "recommendation": None,
        "escalate": False,
    }
