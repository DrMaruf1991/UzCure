"""Call 3 asks for what the server reads, checks what a plan prescribes, and
the bounded repair is sent what it repairs.

LEDGER D3-4 / OM-42: the verifier was asked for `policy_rule_ids` on every
verdict (the strict wire made it required) and nothing read it (3 of 1,104
rows filled). It is no longer asked for; rows recorded before still grade.

LEDGER LM-13 / OM-83: the verify checklist never named the exercise dose,
progression/regression/hold criteria or monitoring, and a refusal could arrive
with no reason code, so the doctor's review item showed a refusal without a
reason. The checklist names them; a reasonless refusal stays a refusal and its
record says the reason was not stated.

LEDGER V2-R1 (OM-37 residual, B-10, E-06, L-16; audit-2 H3): every repair
message carried the complete plan schema (~4k tokens) whatever it repaired. It
now carries the schema of each rejected leaf; the server still validates the
replacement against the whole plan schema.

Driven through the real CandidatePipeline with bench doubles (no network).
"""

from __future__ import annotations

import json

import pytest

from app.features.plan_generation.application.llm_functions import (
    VERIFY_COMPLETE_ARTIFACT_PROMPT,
)
from tests.bench import candidate_hooks
from tests.replay.staging_corpus import load_corpus, replay
from tests.unit.test_candidate_final_plan_contract import run


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


_GOAL = "phases.0.goal"


def test_the_verifier_is_not_asked_for_policy_rule_ids():
    seen = {}

    def verify(req, value):
        seen.setdefault("schema", json.dumps(req.tool_schema))
        return candidate_hooks.verify(req, value)

    outcome, _ = run({**candidate_hooks.HOOKS, "verify_complete_artifact": verify})
    assert outcome.disposition == "PROCEED" and outcome.artifact is not None, outcome.failure
    assert "policy_rule_ids" not in seen["schema"]
    assert "policy rule IDs" not in VERIFY_COMPLETE_ARTIFACT_PROMPT


_JOBS = {job.short: job for job in load_corpus()}


@pytest.mark.skipif(not _JOBS, reason="protected staging replay corpus not supplied")
def test_verdict_rows_recorded_with_policy_rule_ids_still_grade():
    """32 recorded staging verdict rows carry the old key; their jobs still deliver."""
    carrying = sorted(
        short for short, job in _JOBS.items()
        for call in job.calls
        if call["stage"] == "verify_complete_artifact" and job.job.get("status") == "succeeded"
        and any("policy_rule_ids" in row for row in (call.get("response_json") or {}).get("verdicts") or [])
    )
    assert carrying
    for short in carrying:
        result = replay(_JOBS[short])
        assert result.error is None and result.outcome.artifact is not None, (short, result.error)


def test_the_verify_checklist_names_dose_progression_and_monitoring():
    checklist = VERIFY_COMPLETE_ARTIFACT_PROMPT.split("Verify:", 1)[1].split("For every claim return:", 1)[0]
    assert "dose" in checklist
    assert "progression, regression and hold criteria" in checklist
    assert "monitoring" in checklist
    asked = VERIFY_COMPLETE_ARTIFACT_PROMPT.split("For every claim return:", 1)[1].split("Allowed verdicts:", 1)[0]
    assert "at least one for every verdict other than SUPPORTED" in asked


def test_a_refusal_without_a_reason_is_recorded_as_such():
    refused = {}

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        if req.generation_stage == "verify_complete_artifact":
            refused["path"] = _GOAL
            for row in value["verdicts"]:
                if row["claim_path"] == refused["path"]:
                    row.update(verdict="UNSUPPORTED", reason_codes=[], repairable=False)
        return value

    outcome, _ = run({**candidate_hooks.HOOKS, "verify_complete_artifact": verify})
    items = [i for i in outcome.verification_issues if i["claim_path"] == refused["path"]]
    assert items, outcome.verification_issues
    assert items[0]["reason_codes"] == ["VERIFIER_REASON_NOT_STATED"]
    assert items[0]["verdict"] == "UNSUPPORTED", "a reasonless refusal stays a refusal"


def test_a_rejected_leaf_is_sent_to_no_repair_and_is_never_delivered():
    """Was: the repair receives the rejected leaf's schema, not the whole plan
    schema. Under the three-call contract (owner, 2026-10-09) no repair request
    is built at all: nothing about the rejected leaf leaves the process after
    VERIFY, and the leaf (a required phase goal) is withheld and never delivered;
    the doctor writes it before approval (one delivery path, R-W7-1)."""
    from app.features.plan_generation.application.approval_use_case import _blank_required_leaves

    seen = {}

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == _GOAL:
                row.update(verdict="UNSUPPORTED", reason_codes=["X"], repairable=True,
                           support_in_context=True, repair_instruction="narrow it")
        return value

    def repair(req, value):
        seen["message"] = json.loads(req.user_message)
        return candidate_hooks.repair(req, value)

    outcome, provider = run({**candidate_hooks.HOOKS, "verify_complete_artifact": verify,
                             "repair_rejected_artifact_paths": repair})
    assert "message" not in seen
    assert [c.stage for c in provider.calls] == [
        "assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"]
    assert _GOAL in outcome.withheld_paths
    assert outcome.disposition == "PROCEED" and _GOAL in _blank_required_leaves(outcome.artifact["plan"])
