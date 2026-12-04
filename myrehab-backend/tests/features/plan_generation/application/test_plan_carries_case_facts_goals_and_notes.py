"""The plan carries what the doctor's workstation needs to review it (2026-09-26).

* `case_facts`: the patient facts layer 1 extracted AND the server
  verified against the doctor's own text, each with its verbatim quotation.
  The review screen had no structured context at all: the facts existed, were
  verified, and were dropped at the plan boundary. A fact that failed its
  quotation check is never in it.
* `goals`: draft objectives may be authored and verified, then edited through
  the attributed Doctor edit path.

Case facts remain server-owned. Goals participate in the author wire schema and
its checkpoint contract hash. The doctor-notes section was retired on
2026-10-01: a legacy `doctor_notes` key is not part of the plan contract.
"""

from __future__ import annotations

import asyncio
from copy import deepcopy

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.application.candidate_runner import to_generation_outcome
from app.features.plan_generation.domain.entities import GeneratedPlan
from app.features.plan_generation.infrastructure import fixture_provider as fp
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchExerciseRepo, bench_pool
from tests.features.plan_generation.application.test_each_finding_names_its_own_item import (
    CASE,
    INVENTED,
    SENTENCES,
    _assess_like_e7df28f5,
)


@pytest.fixture
def plan(monkeypatch):
    original = fp._CANDIDATE_ANSWERS["assess_patient_context"]
    monkeypatch.setitem(
        fp._CANDIDATE_ANSWERS, "assess_patient_context", _assess_like_e7df28f5(original)
    )

    async def no_sleep(_):
        pass

    pipeline = CandidatePipeline(
        llm=CandidateRecoveryProvider(fp.FixtureLLMProvider(), sleep=no_sleep),
        evidence_retriever=fp.FixtureEvidenceRetriever(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    outcome = asyncio.run(
        pipeline.run(case_text=CASE, target_language="uz-cyrl", source_ids=["case_history"])
    )
    assert outcome.disposition == "PROCEED", outcome.findings[-3:]
    return to_generation_outcome(outcome, "uz-cyrl").plan.model_dump()


def test_the_plan_carries_the_verified_clinical_context(plan):
    quotes = [row["source_quote"] for row in plan["case_facts"]]
    # Verbatim sentences and realigned quotations (now verbatim case text).
    assert quotes == SENTENCES, quotes
    assert {row["category"] for row in plan["case_facts"]} == {"source_excerpt"}
    assert {row["annotation_authority"] for row in plan["case_facts"]} == {"unverified"}
    assert {row["assessment_annotations"]["category"] for row in plan["case_facts"]} >= {"index_condition", "past_problem"}
    assert all(row["temporality"] == "" for row in plan["case_facts"])


def test_a_fact_that_failed_verification_never_reaches_the_context(plan):
    assert INVENTED not in [row["source_quote"] for row in plan["case_facts"]]


def test_goals_are_part_of_the_plan_contract_and_doctor_notes_are_not():
    plan = GeneratedPlan.model_validate(
        {
            **_minimal(),
            "goals": [
                {"text": "Walk outdoors without a cane within 12 weeks", "kind": "primary"},
                {"text": "Dress independently", "kind": "functional", "measure": "Barthel dressing item 10/10"},
            ],
            "doctor_notes": [{"text": "Review blood pressure log at every visit", "section": "monitoring"}],
        }
    )
    assert [goal.kind for goal in plan.goals] == ["primary", "functional"]
    assert "doctor_notes" not in plan.model_dump()


def test_the_model_cannot_author_verified_case_facts():
    from app.features.plan_generation.application.llm_functions import _SERVER_OWNED_PLAN_FIELDS

    assert "case_facts" in _SERVER_OWNED_PLAN_FIELDS
    assert "goals" not in _SERVER_OWNED_PLAN_FIELDS


def _minimal():
    from tests.unit.test_candidate_delivery_path_edit import _plan

    return deepcopy(_plan())
