"""Unit tests for GeneratedPlan validation behaviour.

Covers: complete LLM responses pass through unchanged; partial responses for
the two active verdict values (proceed/caution) still fail validation as
required (all body fields are mandatory).

The legacy "escalate"/"monitoring_only" fallback validator that used to
synthesize placeholder phases has been removed — those strings now coerce to
CAUTION via Verdict._missing_ and a complete plan body is always required.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.domain import GeneratedPlan, Verdict


class TestFallbackDoesNotInterfereWithCompleteResponses:
    """When LLM emits a complete response, the fallback must not overwrite real data."""

    def test_complete_proceed_plan_unchanged(self) -> None:
        complete = {
            "verdict": "proceed",
            "plan_metadata": {
                "patient_name": "Jasur",
                "patient_id": "8",
                "diagnosis_short": "Post-TKR rehab",
                "start_date": "2026-05-08",
                "total_duration_weeks": 12,
                "reward_day": "Yakshanba",
                "post_discharge_cap_weeks": 4,
                "post_discharge_note": "Standart kuzatuv",
            },
            "phases": [
                {
                    "phase_number": 1,
                    "phase_name": "Acute",
                    "duration": "1w",
                    "goal": "ROM 90",
                    "exercises": [
                        {
                            "name": "Heel slides",
                            "frequency": "3x/day",
                            "notes": "Within pain tolerance",
                            "has_video": True,
                        }
                    ],
                },
                {
                    "phase_number": 2,
                    "phase_name": "Strength",
                    "duration": "3w",
                    "goal": "ROM 110",
                    "exercises": [
                        {
                            "name": "Mini squat",
                            "frequency": "3x/day",
                            "notes": "30-60 deg",
                            "has_video": False,
                        }
                    ],
                },
            ],
            "medication_schedule": [],
            "drug_interactions": [],
            "diet_plan": {
                "tailored_for": [],
                "recommended_foods": [],
                "foods_to_avoid": [],
                "supplements": [],
                "additional_recommendations": [],
            },
            "safety_alerts": [{"alert": "ok", "detail": "ok"}],
            "actions": {
                "approve_button": "Tasdiqlash",
                "edit_button": "Tahrirlash",
                "reject_button": "Rad",
            },
        }
        plan = GeneratedPlan.model_validate(complete)
        assert plan.verdict == Verdict.PROCEED
        assert len(plan.phases) == 2
        assert plan.phases[0].phase_name == "Acute"
        assert plan.phases[1].phase_name == "Strength"
        assert plan.plan_metadata.patient_name == "Jasur"
        assert plan.is_actionable is True

    def test_proceed_without_body_fails_validation(self) -> None:
        """verdict=proceed alone (without rehab body) MUST fail — fallback only
        fires for emergency verdicts."""
        with pytest.raises(Exception):  # ValidationError
            GeneratedPlan.model_validate({"verdict": "proceed"})

    def test_caution_without_body_fails_validation(self) -> None:
        with pytest.raises(Exception):
            GeneratedPlan.model_validate({"verdict": "caution"})
