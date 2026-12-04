"""LM-11: identical verifier judgements in a different order make the same artifact.

The verifier writes its verdict rows (and the bounded repair its patches) in an
order that varies from run to run even when every judgement is the same. The
server read that order wherever it kept "the first" row - the refused
descendant that governs its leaf, the one coverage row of a unit, the repair's
rejected-path list - and stored the rows as they arrived, so the delivered
artifact and its signature changed with the model's writing order alone. That
part of run-to-run variance is the server's, not the model's; it is removed by
putting every answer row in the order the server submitted the question.

Under the three-call contract (owner, 2026-10-09) no repair is bought: the
order-independence now covers the withholding and the repair gate's recorded
classification (the rejected-path list the repair used to receive).

Measured before the fix (bench, no provider/PubMed/database): reversing the
verdict rows of an otherwise identical verify answer changed
`artifact_signature` and the stored `verdicts` list.

Offline bench only: no provider, PubMed or database call.
"""

from __future__ import annotations

import json

import pytest

from app.features.plan_generation.application.pipeline.verification import (
    canonical_content_order,
    canonical_patch_order,
    canonical_verdict_order,
)
from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_repair_gate_does_not_hold_on_bookkeeping import _echo_replace, _run

REJECTED = {
    "safety_alerts": ("CONTRADICTED", "Change the alert to stop for pain that increases during exercise."),
    "reassessment": ("UNSUPPORTED", "State the reassessment interval as the doctor's decision."),
    "uncertainty": ("UNSUPPORTED", "Name what is uncertain."),
}
# Two refusals beneath one unit: under typed needs the first governs the unit.
DESCENDANTS = {
    "phases.0.exercises.0.instructions": ("UNSUPPORTED", "Restate the instruction from the registry row."),
    "phases.0.exercises.0.name": ("CONTRADICTED", "Use the registry name."),
}


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _arrange(rows: list, order: str) -> list:
    return list(rows) if order == "as_written" else list(reversed(rows))


def _scenario(order: str):
    seen = {"verify": 0, "repair_requests": []}

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        seen["verify"] += 1
        rows = value["verdicts"]
        if seen["verify"] == 1:
            template = dict(rows[0])
            for row in rows:
                if row["claim_path"] in REJECTED:
                    verdict, instruction = REJECTED[row["claim_path"]]
                    row.update(verdict=verdict, repairable=True, repair_instruction=instruction)
            for path, (verdict, instruction) in DESCENDANTS.items():
                row = dict(template)
                row.update(claim_path=path, verdict=verdict, repairable=True,
                           reason_codes=["NOT_ENTAILED"], source_ids=[], repair_instruction=instruction)
                rows.append(row)
        value["verdicts"] = _arrange(rows, order)
        return value

    def repair(req, value):
        seen["repair_requests"].append(req.user_message)
        value = _echo_replace(req, value)
        value["patches"] = _arrange(value["patches"], order)
        return value

    provider = SchemaDrivenProvider(
        hooks={
            **candidate_hooks.HOOKS,
            "verify_complete_artifact": verify,
            "repair_rejected_artifact_paths": repair,
        }
    )
    outcome = _run(provider)
    return outcome, seen


def test_the_artifact_does_not_depend_on_the_order_the_verifier_wrote_its_rows():
    first, seen_first = _scenario("as_written")
    second, seen_second = _scenario("reversed")
    assert first.disposition == second.disposition
    assert not first.repair_used and not second.repair_used
    assert set(REJECTED) <= set(first.withheld_paths), "the scenario exercises the withholding"
    assert first.artifact is not None and second.artifact is not None
    assert first.artifact["artifact_signature"] == second.artifact["artifact_signature"]
    assert json.dumps(first.artifact, sort_keys=True, default=str) == json.dumps(
        second.artifact, sort_keys=True, default=str
    )
    assert list(first.withheld_paths) == list(second.withheld_paths)
    assert list(first.repaired_paths) == list(second.repaired_paths)


def test_the_repair_gate_record_does_not_depend_on_the_order_the_verifier_wrote_its_rows():
    """Was: the repair request does not depend on the order. No request is made;
    the gate's recorded repairable/unrepairable lists are order-independent."""
    first, seen_first = _scenario("as_written")
    second, seen_second = _scenario("reversed")
    assert seen_first["repair_requests"] == seen_second["repair_requests"] == []
    gate = [g for g in first.gates if g["gate"] == "repair"]
    assert gate == [g for g in second.gates if g["gate"] == "repair"]
    assert gate[0]["decision"] == "skipped" and gate[0]["repairable"]


def test_verdict_rows_follow_the_submitted_order_and_nothing_is_lost():
    rows = [
        {"claim_path": "c", "verdict": "SUPPORTED"},
        {"claim_path": "zz_unasked", "verdict": "SUPPORTED"},
        {"claim_path": "a", "verdict": "UNSUPPORTED", "reason_codes": ["Y"]},
        {"claim_path": "a", "verdict": "UNSUPPORTED", "reason_codes": ["X"]},
        {"claim_path": "b", "verdict": "SUPPORTED"},
        {"claim_path": "aa_unasked", "verdict": "SUPPORTED"},
    ]
    submitted = ["a", "b", "c"]
    for arrangement in (rows, list(reversed(rows)), rows[2:] + rows[:2]):
        ordered = canonical_verdict_order(arrangement, submitted)
        assert ordered == canonical_verdict_order(rows, submitted)
        assert [r["claim_path"] for r in ordered] == ["a", "a", "b", "c", "aa_unasked", "zz_unasked"]
        assert sorted(map(json.dumps, ordered)) == sorted(map(json.dumps, rows))
    patches = [{"claim_path": "b"}, {"claim_path": "a"}]
    assert canonical_patch_order(patches, ["a", "b"]) == [{"claim_path": "a"}, {"claim_path": "b"}]
    domains = [{"domain": "y"}, {"domain": "x"}]
    assert canonical_content_order(domains) == canonical_content_order(list(reversed(domains)))
