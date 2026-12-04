"""Contract: an ABSTAINING plan is exempt from claim-graph enforcement at EVERY
boundary, from one shared definition.

Live proof (job b7f87f99, 2026-08-30): claim grounding succeeded and produced a
two-phase graph; the writer correctly abstained, so ``_enforce_fail_closed``
cleared its body; ``apply_grounded_claims`` then compared topology anyway and
raised ``phase topology differs: draft=[] grounded=[1, 2]``, which the worker
reported as ``CLAIM_EVIDENCE_BLOCKED:claim_graph_topology_mismatch``. The
doctor lost the ``abstention_reason`` - the strongest safety signal the system
produces ("do not rehabilitate this patient") - behind an engineering error.

The exemption already existed in ``claim_provenance_failure`` and in the entity
validator. This pins all three to ``claim_graph_applies`` so they cannot drift
apart again.
"""

from copy import deepcopy
from datetime import date
from typing import Any

import pytest

from app.features.plan_generation.domain import GeneratedPlan
from app.features.plan_generation.domain.entities import Verdict

ABSTAINING_VERDICTS = ("insufficient_information", "contraindicated", "evidence_unavailable")


@pytest.fixture
def sample_plan_payload() -> dict[str, Any]:
    """Minimal valid plan. Local to tests/unit (the feature-suite conftest that
    defines the shared fixture is not in scope here)."""

    return {
        "plan_metadata": {
            "patient_name": "Anonim",
            "patient_id": "0",
            "diagnosis_short": "Post-TKA rehabilitation",
            "start_date": str(date.today()),
            "total_duration_weeks": 8,
            "total_duration_days": 56,
            "post_discharge_cap_weeks": 8,
            "post_discharge_note": "Continue independent exercises.",
        },
        "phases": [
            {
                "phase_number": 1,
                "phase_name": "Phase 1",
                "duration": "Week 1",
                "goal": "Pain control and range of motion",
                "exercises": [
                    {
                        "name": "Quadriceps set",
                        "sets": 3,
                        "reps": 10,
                        "duration_minutes": None,
                        "frequency": "Three times daily",
                        "notes": "Supine",
                        "has_video": False,
                        "exercise_id": "FIXTURE-EX-1",
                    }
                ],
            }
        ],
        "medication_schedule": [],
        "drug_interactions": [],
        "diet_plan": {
            "tailored_for": ["Post-op rehabilitation"],
            "recommended_foods": [],
            "foods_to_avoid": [],
            "supplements": [],
            "additional_recommendations": [],
        },
        "safety_alerts": [{"alert": "Fall risk", "detail": "Assist with balance."}],
        "actions": {
            "approve_button": "Approve",
            "edit_button": "Edit",
            "reject_button": "Reject",
        },
        "claim_provenance": [],
    }


def _plan(sample_plan_payload, **updates) -> GeneratedPlan:
    payload = deepcopy(sample_plan_payload)
    payload.update(updates)
    return GeneratedPlan.model_validate(payload)


def test_abstention_contract_is_enforced_by_the_entity_itself(sample_plan_payload):
    """The premise the exemption rests on: draft=[] can ONLY be an abstention."""

    with pytest.raises(ValueError, match="at least one phase"):
        _plan(sample_plan_payload, phases=[])
    with pytest.raises(ValueError, match="abstention_reason"):
        _plan(sample_plan_payload, verdict="contraindicated", abstention_reason="")
    assert Verdict.PROCEED.abstains is False and Verdict.CAUTION.abstains is False
