"""WHAT APPROVAL WAITS ON, THE DOCTOR CAN SEE.

Live on staging, 30 Sep 2026: GET /plans/jobs/{id} returned `__meta` with no
`artifact` for 4 of 4 three-layer jobs, because `_operator_free` removes the
key `artifact` at every depth (routes.py `_OPERATOR_KEYS`). The approval gates
read their records from that artifact (`timeline`, `exercise_drafts`,
`safety_awaiting_doctor`, `disclosure_provenance`, `safety_review`), and the
web client reads the same paths to render the control that resolves each one.
So approval refused a plan for a reason the screen could never show: a dead
end, silent in every test that checked the gate or the screen alone.

The barrier: every gate is evaluated on the STORED result and on the
DOCTOR-FACING view of it; each must reach the same decision. The signature,
statements, verdicts and evidence pack stay operator-only.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.api.routes import _clinical_result_view
from app.features.plan_generation.application import safety_review as sr
from app.features.plan_generation.application.approval_use_case import (
    disclosures_awaiting_doctor,
    exercise_drafts_awaiting_doctor,
    timeline_awaiting_doctor,
)


def _stored() -> dict:
    return {
        "plan_metadata": {"total_duration_weeks": 6},
        "phases": [
            {"phase_name": "Early", "exercises": [{"name": "Sit to stand", "exercise_id": "EX-1"}]}
        ],
        "__meta": {
            "safety": {"pipeline": "three-layer"},
            "artifact": {
                "artifact_signature": "sig-operator-only",
                "statements": [{"statement_id": "s1", "text": "operator-only statement"}],
                "verdicts": [{"claim_path": "x", "verdict": "SUPPORTED"}],
                "evidence_pack": [{"evidence_id": "123", "pmid": "123", "title": "t"}],
                "plan": {"copy": "operator-only plan copy"},
                "timeline": {
                    "state": "AWAITING_DOCTOR",
                    "claim_path": "plan_metadata.total_duration_weeks",
                    "paths": ["plan_metadata.total_duration_weeks"],
                },
                "exercise_drafts": {
                    "phases.0.exercises.0": {"registry_id": "EX-1", "reason": "verify:UNSUPPORTED"}
                },
                "safety_awaiting_doctor": {
                    "safety_alerts.0": {
                        "authored": {"alert": "Call the clinic.", "detail": "The same day."},
                        "reason": "unsupported",
                        "verified": False,
                    },
                    # Signed before 2026-10-01: wording for a retired section.
                    "emergency_action": {"authored": "Retired wording.", "reason": "unsupported", "verified": False},
                },
                "disclosure_provenance": [
                    {"claim_path": "disclosures.0", "verification": "server_source_sentence"}
                ],
                "safety_review": {
                    "state": sr.ACUTE_ACTIVATION_REVIEW,
                    "activation_review_required": True,
                    "reason": "Chest pain at rest today.",
                    "concerns": [{"rule_id": "active_chest_pain_at_rest", "state": "PRESENT"}],
                },
            },
        },
    }


GATES = [
    ("timeline", timeline_awaiting_doctor),
    ("exercise drafts", exercise_drafts_awaiting_doctor),
    ("disclosures", disclosures_awaiting_doctor),
    ("acute review", sr.acute_review_awaiting_doctor),
]


@pytest.mark.parametrize(("name", "gate"), GATES, ids=[g[0] for g in GATES])
def test_the_doctor_view_reaches_the_same_gate_decision_as_the_stored_result(name, gate):
    stored = _stored()
    view = _clinical_result_view(stored)
    assert gate(stored), f"{name}: the fixture must be awaiting the doctor"
    assert gate(view) == gate(stored), f"{name}: approval waits on something the doctor cannot see"


def test_the_screen_receives_the_safety_wording_awaiting_the_doctor():
    view = _clinical_result_view(_stored())
    awaiting = view["__meta"]["artifact"]["safety_awaiting_doctor"]
    assert awaiting["safety_alerts.0"]["authored"]["alert"] == "Call the clinic."
    # A retired section's wording never reaches the screen (contract item 5).
    assert set(awaiting) == {"safety_alerts.0"}
    assert "Retired wording." not in str(view)


def test_the_signature_statements_verdicts_and_evidence_stay_operator_only():
    view = _clinical_result_view(_stored())
    artifact = view["__meta"]["artifact"]
    for key in ("artifact_signature", "statements", "verdicts", "evidence_pack", "plan"):
        assert key not in artifact, key
    body = str(view)
    assert "sig-operator-only" not in body and "operator-only statement" not in body
