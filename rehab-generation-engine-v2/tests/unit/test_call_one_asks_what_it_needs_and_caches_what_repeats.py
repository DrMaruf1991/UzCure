"""Call 1 is told the truth about retrieval, asks the questions the case needs
(medicines included) and sends what repeats across patients where a cache can
reuse it.

LEDGER C5-4 / CB§10: the prompt said "the server searches the full question
first and these [index terms] only when the full question finds nothing"; the
retriever searches the index terms first (evidence_retriever._pubmed_query_forms).

LEDGER C3-7 (h) / OM-85: the static prompt said "Ask every question this case
needs here" while the minimum-evidence splice said "Plan only the minimum".

LEDGER OM-50: the splice made every question REQUIRED and REQUIRED blocking.
On HEAD an unanswered REQUIRED need is a disclosed gap, never a stop; the test
pins that the runtime prompt never calls a need blocking.

LEDGER LM-14 / E-02: Call 1 never planned a medicine/diet question (0 drug
questions with baclofen + gabapentin in the case). The prompt now carries a
contract for medicines, diet and supplements, with no drug list.

LEDGER audit-3 D2-2: the assess routing key hashed the wire schema, whose five
source-id enums differ per patient with chart records.

LEDGER live-A A6: the registry vocabulary (16 KB, identical for every job) sat
after the case text (sort_keys), so it was never part of a cacheable prefix.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.application.llm_functions import ASSESS_PATIENT_CONTEXT_PROMPT
from app.features.plan_generation.application.ports import EvidenceQuery
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider

STAGING = Path(__file__).resolve().parents[2] / "policy_bundles" / "uzcure-rehab-policy-2026-10-03.staging.json"


def _staging_prompt() -> str:
    pipe = CandidatePipeline(llm=None, evidence_retriever=None, exercise_repo=None,
                             policy=bundle_from_payload(json.loads(STAGING.read_text(encoding="utf-8"))))
    return pipe._assessment_prompt()


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _assess_request(case: str, sources: dict[str, str]):
    provider = SchemaDrivenProvider(hooks=candidate_hooks.HOOKS)

    async def no_sleep(_):
        pass

    pipe = CandidatePipeline(llm=CandidateRecoveryProvider(provider, sleep=no_sleep),
                             evidence_retriever=BenchEvidence(), exercise_repo=BenchExerciseRepo(),
                             policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench")
    seen = []
    original = provider.call_with_tool

    async def recording(req):
        seen.append(req)
        return await original(req)

    provider.call_with_tool = recording
    asyncio.run(pipe.run(case_text=case, target_language="en", source_ids=list(sources),
                         source_texts=sources))
    return next(req for req in seen if req.generation_stage == "assess_patient_context")


def test_the_prompt_states_the_search_order_the_retriever_uses():
    from app.features.plan_generation.infrastructure.evidence_retriever import _pubmed_query_forms

    query = EvidenceQuery(condition="knee arthroplasty rehabilitation outcomes", intervention="exercise",
                          population="adults", rehabilitation_phase="subacute",
                          search_condition="knee arthroplasty", search_intervention="exercise")
    assert _pubmed_query_forms(query)[0][2] == "assessor_search_terms"
    assert "searches the full question first" not in ASSESS_PATIENT_CONTEXT_PROMPT
    assert "searches these index terms first" in ASSESS_PATIENT_CONTEXT_PROMPT


def test_the_runtime_prompt_asks_only_the_needed_questions_and_never_calls_one_blocking():
    prompt = _staging_prompt()
    assert "Ask every question this case" not in prompt
    assert "Ask the questions this case needs, and only those." in prompt
    assert "Plan only the minimum external evidence questions" in prompt
    assert "blocking" not in prompt.split("E. RETRIEVAL PLAN", 1)[1].lower()
    assert "disclosed to the doctor as an evidence gap" in prompt


def test_the_runtime_prompt_carries_the_medicine_question_contract():
    prompt = _staging_prompt()
    section = prompt.split("MEDICINES, DIET AND SUPPLEMENTS.", 1)
    assert len(section) == 2, "the medicine contract must survive the minimum-evidence splice"
    contract = section[1].split("\n\n", 1)[0]
    # B2B: the medicine question is the medication safety domains' question.
    assert "safety domains" in contract and "drugs" in contract and "origin_ids" in contract


def test_patients_with_different_chart_sources_share_one_assess_routing_key():
    from app.features.plan_generation.infrastructure.openai_provider import (
        _flatten_system_blocks,
        _to_openai_strict_schema,
        prompt_cache_key_for,
    )

    def key(req):
        routing = req.cache_routing_schema if isinstance(req.cache_routing_schema, dict) else req.tool_schema
        return prompt_cache_key_for(json.dumps(_to_openai_strict_schema(routing), sort_keys=True),
                                    _flatten_system_blocks(req.system))

    case = "Adult after knee surgery. Walking with a frame and clinically stable."
    one = _assess_request(case, {"case_history": case, "chart-101": "Record one."})
    two = _assess_request(case, {"case_history": case, "chart-202": "Record two."})
    assert json.dumps(one.tool_schema) != json.dumps(two.tool_schema), "the wire binds each case's ids"
    assert key(one) == key(two)


def test_the_registry_vocabulary_precedes_the_case_in_the_assess_message():
    first = _assess_request("Adult after knee surgery. Walking with a frame and clinically stable.",
                            {"case_history": "Adult after knee surgery. Walking with a frame and clinically stable."})
    second = _assess_request("Older adult after a fall. Uses a cane at home and is clinically stable.",
                             {"case_history": "Older adult after a fall. Uses a cane at home and is clinically stable."})
    # The message may be compacted on the way (candidate_recovery.lossless_request); order survives.
    assert list(json.loads(first.user_message))[0] == "registry_vocabulary"
    per_case = first.user_message.index('"case"')
    shared = 0
    for a, b in zip(first.user_message, second.user_message):
        if a != b:
            break
        shared += 1
    assert shared >= per_case, (shared, per_case)
