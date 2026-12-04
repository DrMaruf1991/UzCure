"""A content refusal is not a citation-scope objection, whatever its spelling.

The server re-classes a server leaf's UNSUPPORTED verdict as SUPPORTED when
every reason code is about citation scope (`SERVER_LEAF_PROVENANCE_IS_SERVER_
OWNED`). The pattern also matched `<X>_DOES_NOT_ENTAIL_<Y>`, and the verifier
writes that shape for CONTENT refusals. In 72 h of staging (2026-09-29)
thirteen rejected safety leaves were flipped to SUPPORTED that way and ten
were delivered:

    00bdaa68  emergency_stop_criteria.2  EVIDENCE_DOES_NOT_ENTAIL_SPECIFIC_CHEST_PAIN_STOP_CRITERION
    00bdaa68  emergency_action           EVIDENCE_DOES_NOT_ENTAIL_EMERGENCY_CALL_DIRECTION,
                                         EVIDENCE_DOES_NOT_ENTAIL_SAME_DAY_CLINICIAN_CONTACT_DIRECTION
    fd5d29f6  emergency_stop_criteria.0  FACT_DOES_NOT_ENTAIL_PROSPECTIVE_STOP_RULE
    877faafd  emergency_stop_criteria.0  EVIDENCE_DOES_NOT_ENTAIL_ACTION

These tests pin the narrowed rule with those real codes: the verdict stays
UNSUPPORTED and repairable. Under the three-call contract (owner, 2026-10-09)
no repair is bought for it: the refused safety leaf is withheld for the doctor,
never delivered as SUPPORTED.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application import candidate_pipeline as cp
from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_repair_gate_does_not_hold_on_bookkeeping import _run

REAL_CONTENT_CODES = [
    ["EVIDENCE_DOES_NOT_ENTAIL_SPECIFIC_CHEST_PAIN_STOP_CRITERION"],
    ["EVIDENCE_DOES_NOT_ENTAIL_EMERGENCY_CALL_DIRECTION", "EVIDENCE_DOES_NOT_ENTAIL_SAME_DAY_CLINICIAN_CONTACT_DIRECTION"],
    ["FACT_DOES_NOT_ENTAIL_PROSPECTIVE_STOP_RULE"],
    ["EVIDENCE_DOES_NOT_ENTAIL_ACTION"],
]


@pytest.fixture
def hooks(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    return dict(candidate_hooks.HOOKS)


@pytest.mark.parametrize("codes", REAL_CONTENT_CODES)
def test_a_does_not_entail_code_is_content_not_citation_scope(codes):
    assert cp._provenance_only(codes) is False


def test_only_provenance_codes_are_citation_scope():
    assert cp._provenance_only(["PROVENANCE_INCOMPLETE"]) is True
    assert cp._provenance_only(["PROVENANCE_INCOMPLETE", "PROVENANCE_SCOPE_FACT-14_NOT_CITED"]) is True
    assert cp._provenance_only(["PROVENANCE_INCOMPLETE", "EVIDENCE_DOES_NOT_ENTAIL_ACTION"]) is False
    assert cp._provenance_only([]) is False


@pytest.mark.parametrize("codes", REAL_CONTENT_CODES)
def test_a_rejected_safety_leaf_with_a_content_code_is_withheld_not_flipped(hooks, codes):
    """The 00bdaa68 / fd5d29f6 / 877faafd shape: the verifier refuses the
    safety alert on content. The refusal stands, the leaf is withheld for the
    doctor (was: the repair runs), and nothing re-classes it as supported."""

    def refuse(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == "safety_alerts":
                row.update(
                    verdict="UNSUPPORTED",
                    repairable=True,
                    reason_codes=list(codes),
                    repair_instruction="Limit the action to steps the supplied context entails.",
                )
        return value

    provider = SchemaDrivenProvider(
        hooks={**hooks, "verify_complete_artifact": refuse}
    )
    outcome = _run(provider)
    gate = next(g for g in outcome.gates if g.get("gate") == "repair")
    assert "safety_alerts" in gate["repairable"], gate
    assert outcome.repair_used is False
    assert "safety_alerts" in outcome.withheld_paths
    assert outcome.artifact["plan"]["safety_alerts"] == []
    rows = [r for r in outcome.artifact["verdicts"] if r["claim_path"] == "safety_alerts"]
    assert rows and all(r["verdict"] == "UNSUPPORTED" for r in rows)
    flipped = [
        r for r in (outcome.artifact or {}).get("verdicts", [])
        if r["claim_path"] == "safety_alerts"
        and "SERVER_LEAF_PROVENANCE_IS_SERVER_OWNED" in (r.get("reason_codes") or [])
    ]
    assert flipped == [], "a content refusal was re-classed as citation scope"
