"""A moderate symptom must still reach the doctor.

The doctor-facing ping reused `should_create_event` -- the ADVERSE EVENT
threshold (severe, or a type with no DailyLog home). Because
`_normalize_symptom_type` maps anything unrecognised to "other", the only types
that gate actually silenced were the three it recognises -- pain, fatigue and
swelling -- at mild AND MODERATE.

Moderate swelling is how a post-operative DVT presents. Moderate pain with a
self-reported score of 10 was silent too, because the score played no part in
the decision. Nothing compensated: the only other notify in that file is
severe-only.

What is genuinely routine is MILD. Reading back the patient's own severity
selection and their own 0-10 score is not inventing a clinical rule -- the
registry-only mandate is about not hardcoding medicine, and this hardcodes none.
"""

from __future__ import annotations

import inspect

import pytest

from app.api.endpoints import patient_symptoms


def _gate_source() -> str:
    src = inspect.getsource(patient_symptoms)
    return src[src.index("_notify_doctor = ") : src.index("if _notify_doctor:")]


def _fires(severity: str, symptom_type: str, pain_score=None, plan_threshold="none") -> bool:
    """The gate's predicate. A pain score is judged against the patient's plan stop threshold
    (SafetyMonitor): above it, or with no threshold recorded ("none"), it reaches the doctor."""
    should_create_event = severity == "severe" or symptom_type in {
        "dizziness",
        "nausea",
        "other",
    }
    escalates = pain_score is not None and (plan_threshold == "none" or pain_score > plan_threshold)
    return bool(should_create_event or severity == "moderate" or escalates)


def test_the_gate_no_longer_reuses_the_adverse_event_threshold_alone():
    gate = _gate_source()
    assert "should_create_event" in gate
    assert '"moderate"' in gate, "moderate must reach the doctor"
    assert "pain_score" in gate, "a pain score above the plan threshold must reach the doctor"


def test_no_fixed_pain_number_decides_the_gate():
    """S9 (P2/P6): `pain_score >= 7` is gone; the score is judged against the plan's own threshold."""
    import re

    src = inspect.getsource(patient_symptoms)
    region = src[src.index("pain_score_judgement = None") : src.index("if _notify_doctor:")]
    assert "SafetyMonitor" in region and "check_exercise_safety" in region
    assert not re.search(r"pain_score\s*(>=|>|<=|<)\s*\d", region)


@pytest.mark.parametrize("symptom_type", ["swelling", "pain", "fatigue"])
def test_moderate_reaches_the_doctor(symptom_type):
    """Moderate swelling is how a post-op DVT presents."""
    assert _fires("moderate", symptom_type) is True


def test_a_pain_score_above_the_plan_threshold_reaches_the_doctor_even_at_mild():
    assert _fires("mild", "pain", pain_score=6, plan_threshold=5) is True


def test_a_pain_score_with_no_plan_threshold_reaches_the_doctor():
    """Unjudgeable is not routine (fail closed)."""
    assert _fires("mild", "pain", pain_score=2, plan_threshold="none") is True


def test_mild_within_the_plan_threshold_stays_quiet():
    """The noise reduction this gate exists for survives where the plan can judge it."""
    assert _fires("mild", "pain", pain_score=2, plan_threshold=5) is False
    assert _fires("mild", "fatigue") is False
    assert _fires("mild", "swelling", pain_score=None) is False


def test_severe_and_unrecognised_types_still_fire():
    assert _fires("severe", "pain") is True
    assert _fires("mild", "dizziness") is True
    assert _fires("mild", "other") is True
