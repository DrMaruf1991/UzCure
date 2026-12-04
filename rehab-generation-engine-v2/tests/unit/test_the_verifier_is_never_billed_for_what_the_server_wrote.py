"""HX B-02.4, C§3, C§6: the verifier is never billed for a fact the server spliced or derived.

The historical defect (audit 2026-09-03 B-02.4 and AGENT-C §3; old candidate_pipeline.py:3787): the
server spliced patient-fact text into the claim graph (`_canonical_patient_context_claim`, the join of the
declared facts' texts) and then sent that claim to the verifier, whose answer it overrode with an exact
string comparison after the call - a paid question about a string the server itself wrote; the verifier
also re-adjudicated deterministic structure (phase durations, configuration leaves).

In v2 the root no longer exists, and this file pins why, on what the verifier is actually sent:
  * no claim text is server-composed from server data: a server leaf is a reference to the AUTHORED plan
    value at its path (`plan_value_ref`), the only server-created statements are source-localization
    disclosures (an author's translation, whose fidelity is a model question);
  * the server's own deterministic registry dose comparison (`registry_support_statements`) travels as
    support on the exercise leaf, never as a claim of its own;
  * structure the server derives (phase `duration`/`duration_days`, `total_duration_days`) and the verified
    case facts (`case_facts`, attached after the pipeline) are never asked about.
The mutation that re-creates the defect (the registry comparison sent as its own claim) fails this file.

Offline bench only: no provider, PubMed or database call.
"""

from __future__ import annotations

import json

import pytest

from app.features.plan_generation.application.pipeline.plan_metadata import (
    _DERIVED_TIMELINE_METADATA_FIELDS,
    _DERIVED_TIMELINE_PHASE_FIELDS,
)
from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_repair_gate_does_not_hold_on_bookkeeping import _run


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _sent_claims() -> tuple[list[dict], list[dict], object]:
    claims: list[dict] = []
    plans: list[dict] = []
    seen = {"verify": 0}

    def verify(req, value):
        payload = json.loads(req.user_message)
        claims.extend(payload["claims"])
        plans.append(payload["shared_context"]["plan"])
        value = candidate_hooks.verify(req, value)
        seen["verify"] += 1
        if seen["verify"] == 1:
            for row in value["verdicts"]:
                if row["claim_path"] == "safety_alerts":
                    row.update(verdict="CONTRADICTED", repairable=True, repair_instruction="Restate the alert.")
        return value

    outcome = _run(
        SchemaDrivenProvider(
            hooks={
                **candidate_hooks.HOOKS,
                "verify_complete_artifact": verify,
            }
        )
    )
    return claims, plans, outcome


def test_no_claim_is_text_the_server_composed_from_its_own_data():
    claims, _, outcome = _sent_claims()
    # The one verification request is the whole of what the verifier is sent
    # (three paid calls, owner 2026-10-09: there is no recheck to cover).
    assert not outcome.repair_used and outcome.physical_calls == 3
    assert claims
    for claim in claims:
        provenance = claim.get("provenance") or {}
        assert not claim.get("server_built"), claim["claim_path"]
        if claim.get("server_leaf"):
            # The question is the authored value at the path, by reference.
            assert claim.get("plan_value_ref") == claim["claim_path"] and "text" not in claim, claim
            continue
        if provenance.get("derivation_rule_id") == "source_localization":
            assert claim.get("disclosure_source"), claim  # translation fidelity: the model's question
            continue
        assert claim["claim_path"].startswith("statements."), claim
        assert provenance.get("derivation_rule_id") in (None, ""), claim  # the author's own statement


def test_the_servers_registry_comparison_is_support_on_the_leaf_not_a_question():
    claims, _, _ = _sent_claims()
    exercise_leaves = [c for c in claims if c.get("server_leaf") and ".exercises." in c["claim_path"]]
    assert exercise_leaves
    registry_support = [
        row
        for leaf in exercise_leaves
        for row in leaf.get("support") or []
        if (row.get("provenance") or {}).get("channel") == "REGISTRY"
    ]
    assert registry_support, "the bound exercise carries the server's registry comparison as support"


def test_derived_structure_and_case_facts_are_never_asked():
    claims, plans, _ = _sent_claims()
    for claim in claims:
        parts = claim["claim_path"].split(".")
        assert not (parts[0] == "phases" and len(parts) == 3 and parts[2] in _DERIVED_TIMELINE_PHASE_FIELDS), claim
        assert not (parts[0] == "plan_metadata" and parts[-1] in _DERIVED_TIMELINE_METADATA_FIELDS), claim
        assert parts[0] != "case_facts", claim
    assert all("case_facts" not in plan for plan in plans)
