"""An exercise carried into a later phase is ONE exercise progressing, or a different
exercise - never an unexplained copy (root 4.4, UI-R8).

Staging tka 8b29f360 delivers "Gait Training With an Assistive Device" in phases 1, 2
and 3 byte-identical (sets, reps, days, progression); ards 100cedf4 repeats "Wheeled
Walker Gait" three times, differing only in notes (staging-probes/PHASE-PROGRESSION,
before.txt FAIL 2/4). The AUTHOR contract bound phases to progression_need and said
nothing about an exercise carried across phases; VERIFY checked "contradicts itself
across phases" and nothing checked that a repeated row changes; the plan had no
cross-phase identity, so the doctor saw three unrelated cards.

The contract (still exactly three calls): the same exercise in a later phase is a
continuation; AUTHOR states in `change_from_previous_phase` what changes (dose,
intensity, support) or why it deliberately stays the same; the server links the
continuation to the occurrence it continues (`continues_occurrence`); VERIFY refuses
an unchanged continuation with no stated reason (PHASE_REPEAT_WITHOUT_PROGRESSION),
and one VERIFY let through still reaches the doctor as that finding.
"""

from __future__ import annotations

import asyncio
import copy
from collections import Counter

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider

CODE = "PHASE_REPEAT_WITHOUT_PROGRESSION"


def _two_phases(change: str = "", reps_later: int | None = None):
    """AUTHOR hook: phase 2 carries phase 1's first exercise."""

    def author(req, value):
        value = candidate_hooks.author(req, value)
        plan = value["plan"]
        first = plan["phases"][0]
        first["duration_days"] = 28
        first["duration"] = first.get("duration") or "Weeks 1-4"
        later = copy.deepcopy(first)
        later.update(phase_number=2, duration_days=28, duration="Weeks 5-8")
        carried = later["exercises"][0]
        carried["change_from_previous_phase"] = change
        if reps_later is not None:
            carried["reps"] = reps_later
        later["exercises"] = [carried]
        plan["phases"].append(later)
        return value

    return author


def _run(hooks):
    calls = []

    class Counting(SchemaDrivenProvider):
        async def call_with_tool(self, request):
            calls.append(request.generation_stage)
            return await super().call_with_tool(request)

    async def no_sleep(_):
        pass

    pipe = CandidatePipeline(
        llm=CandidateRecoveryProvider(Counting(hooks={**candidate_hooks.HOOKS, **hooks}), sleep=no_sleep),
        evidence_retriever=BenchEvidence(), exercise_repo=BenchExerciseRepo(),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench",
    )
    outcome = asyncio.run(pipe.run(
        case_text="Adult after right knee surgery. Walking with a frame and clinically stable. No pain at rest.",
        target_language="en", source_ids=["case_history"], presentation_contract_version="clinical_master/1",
    ))
    return outcome, calls


@pytest.fixture(autouse=True)
def _small(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def test_the_author_contract_states_continuation_and_the_verifier_refuses_an_unexplained_copy():
    from app.features.plan_generation.application import llm_functions as lf

    author_prompt = lf.AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT
    assert "change_from_previous_phase" in author_prompt and "SAME EXERCISE IN A LATER PHASE" in author_prompt
    assert CODE in lf.VERIFY_COMPLETE_ARTIFACT_PROMPT
    exercise = lf.GROUNDED_REHAB_PLAN_SCHEMA["properties"]["plan"]["properties"]["phases"]["items"][
        "properties"]["exercises"]["items"]
    assert "change_from_previous_phase" in exercise["properties"]
    assert "continues_occurrence" not in exercise["properties"]  # the server's link, never authored
    assert "occurrence_id" not in exercise["properties"]


def test_the_server_links_each_continuation_to_the_occurrence_it_continues():
    from app.features.plan_generation.domain.phase_continuity import link_continuations
    from app.features.plan_generation.domain.plan_rows import stamp_rows

    plan = {"phases": [
        {"exercises": [{"name": "Gait", "exercise_id": "TKA_GAIT"}, {"name": "Stairs", "exercise_id": "STAIRS"}]},
        {"exercises": [{"name": "Gait", "exercise_id": "TKA_GAIT"}, {"name": "Bridge"}]},
        {"exercises": [{"name": "Gait", "exercise_id": "TKA_GAIT"}, {"name": "bridge"}, {"name": "Stairs",
                                                                                         "exercise_id": "STAIRS"}]},
    ]}
    stamp_rows(plan)
    link_continuations(plan)
    occ = lambda p, e: plan["phases"][p]["exercises"][e]["occurrence_id"]  # noqa: E731
    cont = lambda p, e: plan["phases"][p]["exercises"][e].get("continues_occurrence", "")  # noqa: E731
    assert cont(0, 0) == "" and cont(1, 1) == ""
    assert cont(1, 0) == occ(0, 0) and cont(2, 0) == occ(1, 0)  # the latest earlier occurrence
    assert cont(2, 2) == occ(0, 1)  # it continues across a phase without it
    assert cont(2, 1) == occ(1, 1)  # an exercise without a registry id: its own name, compared whole


def test_an_unchanged_continuation_the_verifier_refuses_is_withheld_alone():
    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == "phases.1.exercises.0":
                row.update(verdict="CONTRADICTED", repairable=False, reason_codes=[CODE])
        return value

    outcome, calls = _run({"author_grounded_rehabilitation_plan": _two_phases(), "verify_complete_artifact": verify})
    assert Counter(calls) == Counter({"assess_patient_context": 1, "author_grounded_rehabilitation_plan": 1,
                                      "verify_complete_artifact": 1})
    assert "phases.1.exercises.0" in outcome.withheld_paths
    assert "phases.0.exercises.0" not in outcome.withheld_paths


def test_an_unchanged_continuation_the_verifier_let_through_reaches_the_doctor():
    outcome, _ = _run({"author_grounded_rehabilitation_plan": _two_phases()})
    plan = outcome.artifact["plan"]
    carried = plan["phases"][1]["exercises"][0]
    assert carried["continues_occurrence"] == plan["phases"][0]["exercises"][0]["occurrence_id"]
    [finding] = [f for f in outcome.findings if f.get("kind") == CODE.lower()]
    assert finding["paths"] == ["phases.1.exercises.0"]
    assert finding["subjects"]["phases.1.exercises.0"]["occurrence_id"] == carried["occurrence_id"]


@pytest.mark.parametrize("change,reps", [("Repetitions rise from 10 to 15.", 15),
                                         ("Kept unchanged: the surgeon's 6-week restriction holds.", None)])
def test_a_stated_progression_or_reason_is_a_continuation_not_a_copy(change, reps):
    outcome, _ = _run({"author_grounded_rehabilitation_plan": _two_phases(change, reps)})
    assert not [f for f in outcome.findings if f.get("kind") == CODE.lower()]
    plan = outcome.artifact["plan"]
    assert plan["phases"][1]["exercises"][0]["change_from_previous_phase"] == change
    assert plan["phases"][1]["exercises"][0]["continues_occurrence"]
