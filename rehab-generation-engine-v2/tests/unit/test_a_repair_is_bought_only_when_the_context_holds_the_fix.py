"""A repair is bought only when the supplied context already holds what the fix needs.

The bounded repair may not introduce any new source, fact, PMID or registry ID.
A refusal whose correction needs support the context does not contain can only
be withheld, yet the verifier's `repairable` flag did not say so, and the repair
was bought anyway. Measured on staging (calls table, 2026-09-29 .. 10-01, audit E):
35 of 129 repairs delivered nothing ($4.01, 478 s); 195 of 599 patches were
ABSTAIN or WITHHOLD. The verifier now answers `support_in_context` per claim.

Offline bench only (SchemaDrivenProvider): no provider, PubMed or database call.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application.function_router import needs_repair
from app.features.plan_generation.application.llm_functions import ARTIFACT_VERIFICATION_SCHEMA
from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _verify_refusing_one_statement(rounds, *, support_in_context: bool):
    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        rounds["n"] += 1
        if rounds["n"] == 1:
            row = next(r for r in value["verdicts"] if str(r["claim_path"]).startswith("statements."))
            row.update(
                verdict="UNSUPPORTED",
                repairable=True,
                support_in_context=support_in_context,
                reason_codes=["NO_SUPPORT_FOR_DOSE"],
                repair_instruction="State the dose the cited source supports.",
            )
        return value

    return verify


def test_the_verifier_must_state_whether_the_context_holds_the_fix():
    from app.features.plan_generation.infrastructure.openai_provider import _to_openai_strict_schema

    item = ARTIFACT_VERIFICATION_SCHEMA["properties"]["verdicts"]["items"]
    assert item["properties"]["support_in_context"] == {"type": "boolean"}
    # Optional server-side (rows recorded before the field stay valid) but
    # required on the wire: the model always answers it.
    wire = _to_openai_strict_schema(ARTIFACT_VERIFICATION_SCHEMA)["properties"]["verdicts"]["items"]
    assert "support_in_context" in wire["required"]
    assert "boolean" in str(wire["properties"]["support_in_context"])


def test_a_refusal_whose_support_is_absent_buys_no_repair():
    rounds = {"n": 0}
    outcome, provider = run(
        {
            **candidate_hooks.HOOKS,
            "verify_complete_artifact": _verify_refusing_one_statement(rounds, support_in_context=False),
        }
    )
    assert outcome.disposition == "PROCEED", outcome.findings
    assert [c.stage for c in provider.calls] == [
        "assess_patient_context",
        "author_grounded_rehabilitation_plan",
        "verify_complete_artifact",
    ], "a repair was bought for support the context does not hold"


def test_a_refusal_the_context_can_fix_is_classified_repairable_and_still_withheld():
    """Was: ... is still repaired. Under the three-call contract (owner,
    2026-10-09) no repair is bought whatever the context holds: the gate records
    the claim as repairable (support_in_context still decides that class) and
    the claim is withheld for the doctor with the contract's reason."""
    rounds = {"n": 0}
    outcome, provider = run(
        {
            **candidate_hooks.HOOKS,
            "verify_complete_artifact": _verify_refusing_one_statement(rounds, support_in_context=True),
        }
    )
    assert [c.stage for c in provider.calls] == [
        "assess_patient_context",
        "author_grounded_rehabilitation_plan",
        "verify_complete_artifact",
    ]
    gate = next(g for g in outcome.gates if g.get("gate") == "repair")
    assert gate["repairable"] and all(path.startswith("statements.") for path in gate["repairable"])
    assert gate["decision"] == "skipped"
    assert set(gate["repairable"]) <= set(outcome.withheld_paths)


def test_needs_repair_reads_the_field_and_keeps_rows_that_predate_it():
    absent = {"claim_path": "statements.1", "verdict": "UNSUPPORTED", "repairable": True, "support_in_context": False}
    present = {"claim_path": "statements.2", "verdict": "UNSUPPORTED", "repairable": True, "support_in_context": True}
    legacy = {"claim_path": "statements.3", "verdict": "UNSUPPORTED", "repairable": True}
    call, _, paths = needs_repair([absent, present, legacy])
    assert call is True
    assert paths == ["statements.2", "statements.3"]
    assert needs_repair([absent])[0] is False
