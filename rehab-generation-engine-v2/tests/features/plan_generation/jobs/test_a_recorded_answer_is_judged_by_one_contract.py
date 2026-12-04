"""An answer is valid or not by ONE definition, whether it is graded live or replayed.

Measured on the release gate (2026-10-07, exact-receipt scenario): the author's
answer was delivered to its call row after its process died; the successor
refused the receipt (`schema_violations`: "'actions' was unexpected"), recorded the
paid request abandoned and bought the author again. Live grading accepts the same
answer: `current_author_answer` drops the keys the author contract retired or the
server owns (llm_functions, HX B-09 / L-17) before grading, but the replay paths
(completed_receipt, checkpoint adoption, historical settlement, presentation
refresh) validated the raw stored answer. Two validators for one answer: what was
accepted and paid for was later treated as missing.
"""
from __future__ import annotations

import ast
import pathlib

from app.features.plan_generation.application import llm_functions
from app.features.plan_generation.infrastructure.candidate_checkpoint import completed_receipt
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_job import PlanGenerationJob

AUTHOR = "author_grounded_rehabilitation_plan"
SCHEMA = {
    "type": "object",
    "properties": {"plan": {"type": "object", "properties": {"goal": {"type": "string"}},
                            "additionalProperties": False}},
    "required": ["plan"],
    "additionalProperties": False,
}


def _receipt(factory, answer, stage=AUTHOR):
    with factory() as db:
        db.add(PlanGenerationJob(id="receipt-job", doctor_id=7, clinic_id=11, request_payload={},
                                 request_hash="receipt-hash", status="running", attempt_count=2))
        db.add(PlanGenerationCall(job_id="receipt-job", attempt_no=1, stage=stage, prompt_sha="p",
                                  outcome="completed", response_json=answer))
        db.commit()
        record = {"stage": stage, "prompt_sha": "p", "schema": SCHEMA, "episode_floor": 0}
        return completed_receipt(db, "receipt-job", record, current_floor=lambda: 0)


def test_a_stored_author_answer_with_a_server_owned_key_replays(factory):
    answer = {"plan": {"goal": "walk", "actions": {"approve_button": "Approve"}}}
    assert llm_functions.answer_schema_violations(AUTHOR, answer, SCHEMA) == []
    assert _receipt(factory, answer) is not None


def test_a_genuinely_invalid_answer_is_still_refused(factory):
    assert _receipt(factory, {"plan": {"goal": "walk", "invented": 1}}) is None


def test_only_the_author_contract_drops_its_own_keys(factory):
    other = "verify_complete_artifact"
    answer = {"plan": {"goal": "walk", "actions": {}}}
    assert llm_functions.answer_schema_violations(other, answer, SCHEMA) != []


def test_no_stored_answer_is_validated_outside_the_one_contract():
    """Every schema check of a recorded answer (`.response_json`, a replayed
    `tool_input`) goes through llm_functions.answer_schema_violations."""
    root = pathlib.Path(llm_functions.__file__).resolve().parents[1]
    offenders = []
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", None))
                    == "schema_violations" and node.args):
                source = ast.unparse(node.args[0])
                if "response_json" in source or "tool_input" in source:
                    offenders.append(f"{path.relative_to(root)}:{node.lineno}: {source}")
    assert offenders == [], offenders
