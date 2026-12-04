"""Plan-approval safety gate enforces functional contracts, not hardcoded rules.

Architectural mandate: UzCure must be universal and evidence-governed. The ONLY
thing hardcoded in the internal repo is the exercise registry. Red-flag,
drug-interaction and contraindication reasoning is the LLM's evidence-grounded,
patient-specific plan content — NOT a hardcoded keyword/regex rule engine that
only covers a fixed set of diagnoses.

Consequently `validate_plan_safety` no longer runs the deterministic
`screen_case_for_safety` red-flag engine (or any condition-specific keyword
table). What it DOES enforce are functional contracts that hold for any
condition. Plan-level emergency content (red flags, stop criteria, emergency
action) was retired with the clearance section on 2026-10-01 (owner decision):
three-layer plans never carry it, so its absence is the normal state and no
longer forces a [CRITICAL] acknowledgement or a mandatory checklist tick.
"""
from types import SimpleNamespace

from app.api.endpoints.plan_approval import validate_plan_safety


class _Q:
    def filter(self, *a, **k):
        return self

    def order_by(self, *a, **k):
        return self

    def first(self):
        return None


class _DB:
    """No queries are needed by the gate anymore; return an empty result set."""

    def query(self, model):
        return _Q()


def _plan(diagnosis, red_flags=None, stop_criteria=None):
    return SimpleNamespace(
        patient_id=1,
        diagnosis=diagnosis,
        red_flags=red_flags if red_flags is not None else ["Stop if chest pain"],
        stop_criteria=stop_criteria if stop_criteria is not None else ["SpO2 < 90%"],
        duration_rationale="evidence-based",
        weight_bearing_status="full",
    )


def test_absent_red_flags_raise_no_warning_once_the_emergency_criteria_are_retired():
    # Red flags are the legacy name of the retired emergency criteria: a
    # three-layer plan never carries them, and every legacy validate fired a
    # [CRITICAL] acknowledgement on every plan (ledger L-39).
    plan = _plan("Chronic low back pain", red_flags=[])
    result = validate_plan_safety(plan, [], _DB())

    assert not any(w.startswith("[CRITICAL]") for w in result.warnings), result.warnings
    assert result.missing_red_flags is False


def test_the_checklist_no_longer_requires_a_red_flags_tick():
    from app.api.endpoints.plan_approval import (
        ApprovalChecklist,
        _validate_required_approval_checklist,
    )

    _validate_required_approval_checklist(
        ApprovalChecklist(
            progression_defined=True, contraindications_reviewed=True, red_flags_defined=False
        )
    )


def test_absent_stop_criteria_raise_no_warning_once_the_section_is_retired():
    # The plan-level stop criteria were retired on 2026-10-01: their absence is
    # the normal state and must not force a [CRITICAL] acknowledgement.
    plan = _plan("Chronic low back pain", stop_criteria=[])
    result = validate_plan_safety(plan, [], _DB())

    assert not any("stop" in w.lower() for w in result.warnings), result.warnings
    assert not hasattr(result, "missing_stop_criteria")


def test_no_hardcoded_clinical_screen_fires_on_acute_diagnosis():
    # Universality guard: a well-formed plan whose diagnosis text contains
    # words a hardcoded red-flag engine would have keyword-matched ("acute
    # stroke", "cauda equina") must NOT trigger any CRITICAL warning. The gate
    # no longer embeds condition-specific clinical knowledge — that reasoning
    # lives in the LLM's evidence-grounded plan content and the doctor review.
    for diagnosis in (
        "Acute stroke with left hemiplegia",
        "Low back pain with saddle anesthesia and urinary retention",
        "Post-op ACL reconstruction, knee",
    ):
        plan = _plan(diagnosis)
        result = validate_plan_safety(plan, [], _DB())
        critical = [w for w in result.warnings if w.startswith("[CRITICAL]")]
        assert critical == [], (
            f"a hardcoded clinical screen fired on '{diagnosis}': {critical}"
        )
