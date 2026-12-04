"""The bounded repair may keep or replace a registry-bound exercise with a
registry-bound exercise; it may never unbind one, and an exercise it cannot
bind is withheld to the doctor as a draft, never a lost plan.

Staging job f3b3bcee (uz, 2026-09-29): assess, author, verify, repair and
recheck all completed, then the run failed at `bind_demonstrations` with
CANDIDATE_TECHNICAL_FAILURE:registry_binding_missing and the whole plan was
lost. Two ways a repaired exercise reaches the binding step without a binding
the registry made, both reproduced here on origin/main aceec82d:

1. The repair's REPLACE value omits `exercise_id` (the repair prompt never
   asks it to keep one). `_apply_patches` accepted it, the post-repair bind
   found no row, and the final bind re-labelled the exercise `ai_suggested`
   with the registry's own name: the registry binding, its reviewed
   instructions and its video were silently dropped from a verified plan.
2. The repair's REPLACE value names another offered registry row that has no
   stored translation in the plan language. The post-repair bind raised
   RegistryTranslationUnavailable and `_run` stopped the job
   REGISTRY_BINDING_MISSING - one unbindable repaired value cost every
   verified part of the plan.

The contract now: `_apply_patches` refuses a replacement of a registry-bound
exercise that is not bound to an offered registry row with a stored name in
the plan language. The refused path is handled exactly like any other
unrepaired rejection: a registry exercise with a registry-supported dose is
delivered as a doctor draft (exercise_awaiting_doctor), anything else is
withheld and disclosed. Offline bench only.
"""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from tests.bench import candidate_hooks
from tests.bench import fixtures as bench_fixtures
from tests.unit.test_candidate_final_plan_contract import run

EXERCISE = "phases.0.exercises.0"


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _refuse_exercise_once():
    rounds = {"n": 0}

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        rounds["n"] += 1
        if rounds["n"] > 1:
            return value  # the recheck supports whatever it is shown
        for row in value["verdicts"]:
            if row["claim_path"] == EXERCISE:
                row.update(verdict="UNSUPPORTED", repairable=True, reason_codes=["NO_SOURCE"],
                           repair_instruction="Remove the unsupported advisory text.")
        return value

    return verify


def _replace_exercise(mutate):
    def repair(req, value):
        value = candidate_hooks.repair(req, value)
        patches = []
        for claim in json.loads(req.user_message or "{}").get("claims") or []:
            text = str(claim.get("text") or "")
            if claim.get("claim_path") == EXERCISE and text.startswith("Plan leaf as authored: "):
                exercise = json.loads(text[len("Plan leaf as authored: "):])
                mutate(exercise)
                patches.append({"claim_path": EXERCISE, "action": "REPLACE",
                                "plan_value_json": json.dumps(exercise), "preserved_reason_codes": []})
        value["patches"] = patches
        return value

    return repair


def test_a_repair_that_drops_the_registry_id_does_not_unbind_the_exercise():
    outcome, provider = run({
        **candidate_hooks.HOOKS,
        "verify_complete_artifact": _refuse_exercise_once(),
        "repair_rejected_artifact_paths": _replace_exercise(lambda e: e.pop("exercise_id", None)),
    })
    assert "repair_rejected_artifact_paths" in [c.stage for c in provider.calls]
    assert outcome.disposition == "PROCEED", outcome.findings
    exercise = outcome.artifact["plan"]["phases"][0]["exercises"][0]
    assert exercise["origin"] == "registry", exercise
    assert str(exercise.get("exercise_id") or "").startswith("BENCH-EX-"), exercise
    assert EXERCISE in outcome.artifact["exercise_drafts"], "the refused registry exercise is the doctor's draft"
    assert EXERCISE not in outcome.repaired_paths, "an unbinding replacement is never accepted as repaired"
    assert any(f.get("kind") == "exercise_awaiting_doctor" for f in outcome.findings), outcome.findings


def test_a_repair_to_an_untranslated_registry_row_is_a_draft_not_a_lost_plan(monkeypatch):
    original = bench_fixtures.bench_pool

    def pool_with_an_untranslated_row(size):
        rows = original(size)
        # The last offered row has no stored Uzbek name: the registry cannot
        # name it in the plan language, so nothing may bind it there.
        rows[-1] = replace(rows[-1], display_name_uz=None, display_name_uz_latn=None)
        return rows

    monkeypatch.setattr(bench_fixtures, "bench_pool", pool_with_an_untranslated_row)
    untranslated = {}

    def repair(req, value):
        untranslated["id"] = f"BENCH-EX-{len(pool_with_an_untranslated_row(24)) - 1:04d}"
        return _replace_exercise(lambda e: e.update(exercise_id=untranslated["id"]))(req, value)

    outcome, provider = run_in("uz", {
        **candidate_hooks.HOOKS,
        "verify_complete_artifact": _refuse_exercise_once(),
        "repair_rejected_artifact_paths": repair,
    })
    assert "repair_rejected_artifact_paths" in [c.stage for c in provider.calls]
    assert outcome.failure != "registry_binding_missing", outcome.findings
    assert outcome.disposition == "PROCEED", outcome.findings
    exercise = outcome.artifact["plan"]["phases"][0]["exercises"][0]
    assert exercise["origin"] == "registry" and exercise["exercise_id"] != untranslated["id"], exercise
    assert EXERCISE in outcome.artifact["exercise_drafts"]


def run_in(language, hooks):
    import asyncio

    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
    from app.features.plan_generation.infrastructure.fixture_provider import script_for_language
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
    from tests.bench.schema_double import SchemaDrivenProvider
    from tests.unit.test_candidate_final_plan_contract import CASE

    provider = SchemaDrivenProvider(hooks=hooks, word=script_for_language(language))

    async def no_sleep(_):
        pass

    pipe = CandidatePipeline(llm=CandidateRecoveryProvider(provider, sleep=no_sleep),
                             evidence_retriever=BenchEvidence(), exercise_repo=BenchExerciseRepo(),
                             policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench")
    outcome = asyncio.run(pipe.run(case_text=CASE, target_language=language, source_ids=["case_history"]))
    return outcome, provider
