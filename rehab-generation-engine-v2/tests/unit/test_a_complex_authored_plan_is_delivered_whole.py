"""A complex plan the author writes reaches the doctor whole (ledger HX CB§12/14, offline half).

Staging (old engine) jobs 75c5f973, 7ae85628, cd25e0a6, 2403fc0e and 6a63b1c0 delivered complex cases
as one phase, one or two exercises and no monitoring. Whether that came from the author's own output
under the staging policy (the recorded root) or from the server can be separated offline: here the
author writes a four-phase plan with five registry exercises per phase and a reassessment schedule,
every exercise supported by the verifier, and the delivered artifact must carry all of it. The wire
caps measured 2026-10-05 (llm_functions.plan_tool_schema: phases <= 8, exercises <= 30 per phase) are
far above it. What a live author writes for a complex case is the remaining, paid, measurement.
"""

from __future__ import annotations

import asyncio
from copy import deepcopy

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_three_stage_pipeline import CASE

PHASES, PER_PHASE = 4, 5


@pytest.fixture(autouse=True)
def few_claims(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _complex_plan():
    ids = [f"BENCH-EX-{n:04d}" for n in range(PHASES * PER_PHASE)]
    plan = candidate_hooks.delivered_plan(ids[:PER_PHASE])
    template = plan["phases"][0]
    phases = []
    for p in range(PHASES):
        phase = deepcopy(template)
        phase.update({"phase_number": p + 1, "phase_name": f"{template['phase_name']} {p + 1}",
                      "goal": f"{template['goal']} {p + 1}"})
        phase["exercises"] = []
        for i, registry_id in enumerate(ids[p * PER_PHASE:(p + 1) * PER_PHASE]):
            exercise = deepcopy(template["exercises"][0])
            exercise.update({"exercise_id": registry_id, "name": f"{exercise['name']} {p}.{i}"})
            phase["exercises"].append(exercise)
        phases.append(phase)
    plan["phases"] = phases
    plan["reassessment"] = [f"{plan['reassessment'][0]} {n}" for n in range(3)]
    return plan


def test_a_four_phase_plan_of_twenty_exercises_is_delivered_whole():
    def author(req, value):
        value = candidate_hooks.author(req, value)
        value["plan"] = candidate_hooks.cite_retrieved(req, _complex_plan())
        value["statements"] = [
            s for s in value["statements"] if not s["claim_path"].startswith("phases.")
        ] + candidate_hooks.statements_for_plan_exercises("src-1", PHASES, PER_PHASE)
        return value

    pipeline = CandidatePipeline(
        llm=SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author}),
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(PHASES * PER_PHASE + 4)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    outcome = asyncio.run(pipeline.run(case_text=CASE, target_language="en", source_ids=["src-1", "src-2"]))
    assert outcome.disposition == "PROCEED", (outcome.failure, outcome.findings[:3])
    delivered = outcome.artifact["plan"]
    assert [len(p["exercises"]) for p in delivered["phases"]] == [PER_PHASE] * PHASES
    assert len(delivered["reassessment"]) == 3
    assert not outcome.withheld_paths
