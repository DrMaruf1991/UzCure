"""Fail-closed / abstention states (audit P0 #3).

The generator can withhold a plan — insufficient_information / contraindicated /
evidence_unavailable — instead of being forced to fabricate phases. These tests
lock the contract end to end: entity shape, verdict reconciliation, and the
approval gate that blocks delivering an abstention.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.domain.entities import GeneratedPlan


def _base() -> dict:
    return {
        "plan_metadata": {
            "patient_name": "PATIENT",
            "patient_id": "13",
            "diagnosis_short": "x",
            "start_date": "2026-07-08",
            "reward_day": "Yakshanba",
            "post_discharge_cap_weeks": 2,
            "post_discharge_note": "n",
        },
        "diet_plan": {
            "tailored_for": [],
            "recommended_foods": [],
            "foods_to_avoid": [],
            "supplements": [],
            "additional_recommendations": [],
        },
        "actions": {"approve_button": "a", "edit_button": "e", "reject_button": "r"},
    }


def _phase() -> dict:
    return {
        "phase_number": 1,
        "phase_name": "P1",
        "duration": "w",
        "goal": "g",
        "exercises": [{"name": "ex", "frequency": "daily", "notes": "", "has_video": False}],
    }


# ── entity contract ────────────────────────────────────────────────────────
def test_proceed_requires_phases():
    with pytest.raises(Exception):
        GeneratedPlan.model_validate({**_base(), "verdict": "proceed", "phases": []})


def test_proceed_with_phases_ok():
    p = GeneratedPlan.model_validate({**_base(), "verdict": "proceed", "phases": [_phase()]})
    assert p.verdict.abstains is False
    assert len(p.phases) == 1


@pytest.mark.parametrize(
    "verdict", ["insufficient_information", "contraindicated", "evidence_unavailable"]
)
def test_abstention_requires_reason_and_clears_phases(verdict):
    # Missing reason -> raise.
    with pytest.raises(Exception):
        GeneratedPlan.model_validate({**_base(), "verdict": verdict, "phases": []})
    # With reason -> valid; phases forced empty; decision maps to caution.
    p = GeneratedPlan.model_validate(
        {**_base(), "verdict": verdict, "abstention_reason": "missing data", "phases": [_phase()]}
    )
    assert p.verdict.value == verdict
    assert p.verdict.abstains is True
    assert p.phases == []
    assert p.decision == "caution"
    assert p.abstention_reason == "missing data"


# ── approval gate blocks delivering an abstention ──────────────────────────
def test_approval_gate_detects_abstention():
    from app.features.plan_generation.application.approval_use_case import _result_abstains

    abstains, reason = _result_abstains(
        {"verdict": "insufficient_information", "abstention_reason": "no weight-bearing status"}
    )
    assert abstains is True
    assert "weight-bearing" in reason

    assert _result_abstains({"verdict": "proceed"}) == (False, "")
    assert _result_abstains({"verdict": "caution"}) == (False, "")
    assert _result_abstains(None) == (False, "")
