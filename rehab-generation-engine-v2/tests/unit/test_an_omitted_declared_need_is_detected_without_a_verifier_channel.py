"""LM-8 evidence: an omission of a DECLARED need is derived by the server.

The verifier grades submitted claims only (`verifier_source_contract.py`: the
wire enum of `claim_path` is the submitted paths), so it cannot write "the plan
omits X". For a need Call 1 declared, it does not have to: under typed-v1 every
verdict row names the `associated_need_ids` it addresses, and
`recommendation_coverage.build_coverage` marks a declared need that no claim
links to as unresolved and generation-blocking. The omission is computed from
the absence of a link, with no extra call and no model-written requirement.
These tests pin that, so a schema channel for declared-need omissions stays
unnecessary (and its absence is proven, not assumed).
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application.recommendation_coverage import build_coverage


def _graph(declared_state: str, linked: bool):
    return build_coverage(
        claims=[{"claim_path": "goals.0", "text": "fixture", "server_leaf": True}],
        verdicts=[{
            "claim_path": "goals.0", "verdict": "SUPPORTED", "requirement_state": "SUPPORTED",
            "source_ids": ["fact-1"], "associated_need_ids": ["q1"] if linked else [],
        }],
        candidates=[], evidence=[],
        assessment={"facts": [{"fact_id": "fact-1", "source_id": "case"}]},
        withheld_paths=[], language="en",
        intake_needs=[{"query_id": "q1", "declared_state": declared_state, "required": True}],
    )


@pytest.mark.parametrize("declared", ["SUPPORTED", "CLINICAL_EVIDENCE_GAP"])
def test_a_declared_need_no_claim_addresses_is_unresolved_and_named(declared):
    need = _graph(declared, linked=False)["intake_requirements"][0]
    assert need["recommendation_ids"] == []
    assert need["state"] != "SUPPORTED"
    # recommendation-coverage/2 (W2, EV-5): an unresolved declared need never stops the job; it is
    # named and requires the doctor's decision before approval.
    assert need["doctor_decision_required"] is True
    assert not need["independently_supported"]


def test_a_declared_need_a_supported_claim_addresses_is_resolved():
    need = _graph("SUPPORTED", linked=True)["intake_requirements"][0]
    assert need["state"] == "SUPPORTED" and need["independently_supported"]


def test_the_verifier_cannot_assign_a_technical_failure_the_server_still_can():
    """W2 handoff (C1-2 analogue for Call 3): a technical failure is this
    system's, not something the verifier can observe. 0 of 1,275 live verifier
    rows used it (staging 2026-10-04 replay corpus)."""
    from app.features.plan_generation.application.llm_functions import ARTIFACT_VERIFICATION_SCHEMA
    from app.features.plan_generation.application.recommendation_coverage import (
        COVERAGE_PROMPT,
        coverage_schema,
    )
    from app.features.plan_generation.application.verifier_source_contract import (
        verifier_source_contract,
    )

    item = coverage_schema(ARTIFACT_VERIFICATION_SCHEMA, ["q1"])["properties"]["verdicts"]["items"]
    assert "TECHNICAL_FAILURE" not in item["properties"]["requirement_state"]["enum"]
    assert "TECHNICAL_FAILURE" not in COVERAGE_PROMPT
    wire = verifier_source_contract(
        [{"claim_path": "goals.0"}], ["fact-1"], coverage_need_ids=["q1"]
    ).schema
    wire_items = wire["properties"]["verdicts"]["items"]
    for branch in wire_items.get("anyOf", [wire_items]):
        assert "TECHNICAL_FAILURE" not in branch["properties"]["requirement_state"]["enum"]
    # The server keeps the state for what only it can see: support with no bound source.
    graph = build_coverage(
        claims=[{"claim_path": "goals.0", "text": "fixture", "server_leaf": True}],
        verdicts=[{"claim_path": "goals.0", "verdict": "SUPPORTED", "requirement_state": "SUPPORTED",
                   "source_ids": [], "associated_need_ids": []}],
        candidates=[], evidence=[], assessment={}, withheld_paths=[], language="en",
    )
    assert graph["recommendations"][0]["state"] == "TECHNICAL_FAILURE"
