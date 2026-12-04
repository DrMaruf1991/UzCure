"""An offline generation is still three logical calls and PROCEEDs without the retired sections.

Runs the real three-layer pipeline on the offline bench (SchemaDrivenProvider,
no network, no provider, no PubMed, no database) in all four plan languages.
Since 2026-10-01 the author schema and prompts ask for no home monitoring, no
doctor notes, no clearance list and no plan-level stop criteria or emergency
action: the run must still take exactly assess -> author -> verify, proceed,
and deliver a plan and verifier questions that name none of those sections.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.candidate_hooks import HOOKS
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider

LOGICAL = (
    "assess_patient_context",
    "author_grounded_rehabilitation_plan",
    "verify_complete_artifact",
)
RETIRED = (
    "monitoring_parameters",
    "doctor_notes",
    "pre_clearance_criteria",
    "emergency_stop_criteria",
    "emergency_action",
)
CASE = (
    "58-year-old man, nine days after right total knee arthroplasty. Flexion 0-85, "
    "extension lag 5 degrees, walking 60 metres with two crutches. Metformin, "
    "amlodipine, rivaroxaban day 9 of 14. Mild dizziness on standing."
)


@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz-cyrl"])
def test_three_logical_calls_proceed_and_no_retired_section_is_authored_or_verified(language):
    word = "alfa" if language in {"en", "uz"} else "алфа"
    sent: dict[str, list[str]] = {}

    def author(req, value):
        sent["author"] = [json.dumps(req.tool_schema, ensure_ascii=False), json.dumps(req.system, ensure_ascii=False)]
        return HOOKS["author_grounded_rehabilitation_plan"](req, value)

    def verify(req, value):
        sent.setdefault("verify", []).extend(
            str(c.get("claim_path")) for c in json.loads(req.user_message)["claims"]
        )
        return HOOKS["verify_complete_artifact"](req, value)

    provider = SchemaDrivenProvider(
        hooks={**HOOKS, "author_grounded_rehabilitation_plan": author, "verify_complete_artifact": verify},
        word=word,
    )
    pipeline = CandidatePipeline(
        llm=provider,
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )

    outcome = asyncio.run(
        pipeline.run(case_text=CASE, target_language=language, source_ids=["src-1", "src-2", "src-3"])
    )

    assert outcome.failure is None, outcome.failure
    assert outcome.disposition == "PROCEED", outcome.findings
    assert outcome.logical_stages == LOGICAL
    # Three logical calls; verification may batch a long claim list into one
    # more physical request of the same layer, but no repair is bought.
    assert {call.stage for call in provider.calls} == set(LOGICAL), "no repair or recheck"
    assert len(provider.calls) <= 4, [call.stage for call in provider.calls]
    plan = outcome.artifact["plan"]
    assert set(RETIRED) & set(plan) == set(), sorted(set(RETIRED) & set(plan))
    assert plan["safety_alerts"], "the one required safety section is still authored"
    # The author was asked for none of them, and the verifier judged none.
    for field in RETIRED:
        assert all(field not in text for text in sent["author"]), field
        assert not any(path.split(".", 1)[0] == field for path in sent["verify"]), field
