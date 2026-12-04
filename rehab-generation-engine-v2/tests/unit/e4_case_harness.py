"""One offline generation of a multi-problem case, through the real pipeline (E4 roots).

Shared by the NEED-1 / EXT / PH / CON / CAD tests. The staging plans these
roots were proven on (hip 092c21f0, TKA 8b29f360, stroke bdd24020, ARDS
100cedf4) are multi-problem cases whose documented impairments, comorbidities
and case-wide restrictions never reached a need, an item or a constraint. This
harness runs ONE such case end to end with no network and no cost:

    Call 1   facts that carry their own ids, needs at two levels, constraints
    server   the real per-need registry retrieval over a static registry and the
             real PubMed retriever over a mocked transport
    Call 2   decisions per need and a plan
    Call 3   verification

through the real recording leaf inside a job ledger opened with the production
cap, so a test can count the physical calls. The case text is test data; no
engine code reads it.
"""

from __future__ import annotations

import asyncio
import copy
import json
from typing import Any, Callable

from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.dispatch_budget import MAX_PHYSICAL_CALLS_PER_JOB
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.features.plan_generation.infrastructure.evidence_retriever import PubMedEvidenceRetriever
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.schema_double import SchemaDrivenProvider

# Test data: five sentences, each one fact. Nothing in the engine reads them.
SENTENCES = (
    "She is five days after a left total hip replacement.",
    "She walks 15 m with a frame today.",
    "Quadriceps strength is 3/5 on the left.",
    "PHQ-9 score is 14.",
    "She has COPD GOLD 3.",
    "The surgeon ordered posterior hip precautions for 6 weeks: no flexion beyond 90 degrees.",
)
CASE = " ".join(SENTENCES)
FACT_ROWS = (
    # (category, field, sentence index)
    ("index_condition", "diagnosis", 0),
    ("functional_status", "mobility", 1),
    ("diagnostic_result", "strength", 2),
    ("diagnostic_result", "mood_scale", 3),
    ("comorbidity", "comorbidity", 4),
    ("alert", "restriction", 5),
)


def facts(source: str, *, with_ids: bool = True) -> list[dict[str, Any]]:
    out = []
    for index, (category, field, sentence) in enumerate(FACT_ROWS):
        row = {
            "category": category, "field": field, "value": SENTENCES[sentence],
            "source_id": source, "source_quote": SENTENCES[sentence], "presence": "present",
            "temporality": "current", "certainty": "confirmed", "reporter": "unknown",
            "laterality": "left" if index in (0, 2) else "unknown",
        }
        if with_ids:
            row["fact_id"] = f"fact-{index + 1:02d}"
        out.append(row)
    return out


def default_needs(source: str) -> list[dict[str, Any]]:
    """A walking need (activity), a strength need (body function),
    a mood need served by education. The COPD fact is cited by no need."""
    return [
        {"need_id": "n-walk", "query": "sit to stand from chair", "origin_ids": [source],
         "need_level": "activity", "served_by": "exercise", "fact_ids": ["fact-02"]},
        {"need_id": "n-quads", "query": "quadriceps setting", "origin_ids": [source],
         "need_level": "body_function", "served_by": "exercise", "fact_ids": ["fact-03"]},
        {"need_id": "n-mood", "query": "depressive symptoms education", "origin_ids": [source],
         "need_level": "body_function", "served_by": "education", "fact_ids": ["fact-04"]},
    ]


def hooks(*, assess_edit: Callable | None = None, author_edit: Callable | None = None,
          verify_edit: Callable | None = None, typed: bool = False):
    state: dict[str, Any] = {}

    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        source = value["facts"][0]["source_id"]
        value["facts"] = facts(source)
        value["field_classifications"] = [
            {"field": f, "classification": "CLINICAL_REQUIRED"} for _, f, _ in FACT_ROWS
        ]
        value["retrieval_needs"] = default_needs(source)
        for query in value["evidence_queries"]:
            query["safety_question"] = False
            if typed:
                query["need_state"] = "CLINICAL_EVIDENCE_GAP"
                query["status"] = "REQUIRED"
        if assess_edit:
            value = assess_edit(value, source) or value
        state["assessment"] = copy.deepcopy(value)
        return value

    def author(req, value):
        value = candidate_hooks.author(req, value)
        payload = json.loads(req.user_message)
        state["author_payload"] = payload
        state["author_schema"] = req.tool_schema
        needs = {n["need_id"]: n for n in payload.get("registry_candidates_by_need") or []}
        state["offered"] = {k: [c["registry_id"] for c in n["candidates"]] for k, n in needs.items()}
        ids = [state["offered"][k][0] for k in needs if state["offered"][k]]
        plan = candidate_hooks.delivered_plan(ids)
        exercises = plan["phases"][0]["exercises"]
        for exercise, need_id in zip(exercises, [k for k in needs if state["offered"][k]]):
            exercise["need_id"] = need_id
            exercise["days_per_week"] = 5
            exercise["frequency"] = "5 days a week"
        value["plan"] = plan
        value["statements"] = [s for s in value["statements"] if not s["claim_path"].startswith("phases.")] + (
            candidate_hooks.statements_for_plan_exercises(candidate_hooks._supplied_ids(req)[0], 1, len(exercises))
        )
        value["need_decisions"] = [
            {"need_id": k, "decision": "REGISTRY", "registry_id": state["offered"][k][0], "reason": "fits",
             "external_query": None}
            if state["offered"][k] else
            {"need_id": k, "decision": "NO_INTERNAL_FIT", "registry_id": None, "reason": "none fits",
             "external_query": {"condition": "hip arthroplasty", "intervention": k,
                                "search_condition": "hip arthroplasty", "search_intervention": "exercise"}}
            for k in needs
        ]
        if author_edit:
            value = author_edit(value, req, state) or value
        if "presentation_texts" in ((req.tool_schema or {}).get("properties") or {}):
            value["presentation_texts"] = candidate_hooks.presentation_texts_for(value)
        state["authored"] = copy.deepcopy(value)
        return value

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        if req.generation_stage == "verify_complete_artifact":
            state.setdefault("verify_request", json.loads(req.user_message))
            state.setdefault("verify_system", " ".join(str(b.get("text", "")) for b in req.system or []))
        if verify_edit:
            value = verify_edit(value, req, state) or value
        return value

    return {**candidate_hooks.HOOKS, "assess_patient_context": assess,
            "author_grounded_rehabilitation_plan": author, "verify_complete_artifact": verify}, state


def staging_policy_payload() -> dict[str, Any]:
    """The bench policy with staging's evidence contract (typed-v1, required-only)."""
    payload = copy.deepcopy(BENCH_POLICY_PAYLOAD)
    payload["evidence_source_requirements"] = {
        "external_search_mode": "required_only", "evidence_need_contract": "typed-v1",
    }
    return payload


def run(job: str, *, configure: Callable | None = None, typed: bool = False, presentation: bool = False, **edits):
    """(outcome, provider, repo, state, ledger rows) of one offline generation.

    `configure(pipeline)` may set a pipeline bound (e.g. the evidence cap) before the run.
    """
    from tests.unit.test_g0_call_ledger import _rows
    from tests.unit.test_orchestrator_registry_first_end_to_end import _OrchestratorRepo

    hook_map, state = hooks(typed=typed, **edits)
    provider = SchemaDrivenProvider(hooks=hook_map)
    repo = _OrchestratorRepo()
    pipeline = CandidatePipeline(
        llm=RecordingLLMProvider(provider), evidence_retriever=PubMedEvidenceRetriever(), exercise_repo=repo,
        policy=bundle_from_payload(staging_policy_payload() if typed else BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    if configure:
        configure(pipeline)
    job_id = f"e4-{job:0>33}"[:36]
    spend_ledger.begin()
    call_ledger.begin(job_id, 1, physical_call_cap=MAX_PHYSICAL_CALLS_PER_JOB)
    from app.features.plan_generation.application.plan_presentations import MASTER_CONTRACT

    # `presentation=True` asks the author for the four presentations (the
    # master contract), so the verifier is asked for fidelity judgements.
    outcome = asyncio.run(pipeline.run(case_text=CASE, target_language="en", source_ids=["case_history"],
                                       **({"presentation_contract_version": MASTER_CONTRACT} if presentation else {})))
    return outcome, provider, repo, state, _rows(job_id)


def stages(provider) -> list[str]:
    return [call.stage for call in provider.calls]
