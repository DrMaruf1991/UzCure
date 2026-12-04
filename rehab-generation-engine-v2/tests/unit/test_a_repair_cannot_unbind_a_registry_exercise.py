"""A withheld claim never unbinds its registry exercise; an exercise the
verifier refused is the doctor's draft, never a lost plan.

Staging job f3b3bcee (uz, 2026-09-29): assess, author, verify, repair and
recheck all completed, then the run failed at `bind_demonstrations` with
CANDIDATE_TECHNICAL_FAILURE:registry_binding_missing and the whole plan was
lost: a repair's replacement had dropped the registry id, or named an offered
row with no stored name in the plan language.

Under the three-call contract (owner, 2026-10-09) no repair can replace the
exercise at all. What stays pinned: a refused registry-bound exercise keeps its
registry binding (origin, id, reviewed instructions), is delivered as a doctor
draft (exercise_awaiting_doctor), and an untranslated row in the offered pool
never turns the refusal into REGISTRY_BINDING_MISSING. Offline bench only.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from tests.bench import candidate_hooks
from tests.bench import fixtures as bench_fixtures
from tests.unit.test_candidate_final_plan_contract import run

EXERCISE = "phases.0.exercises.0"


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _refuse_exercise():
    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == EXERCISE:
                row.update(verdict="UNSUPPORTED", repairable=True, reason_codes=["NO_SOURCE"],
                           repair_instruction="Remove the unsupported advisory text.")
        return value

    return verify


THREE = ["assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"]


def test_a_withheld_claim_never_unbinds_its_registry_exercise():
    """Was: a repair that drops the registry id does not unbind the exercise."""
    outcome, provider = run({**candidate_hooks.HOOKS, "verify_complete_artifact": _refuse_exercise()})
    assert [c.stage for c in provider.calls] == THREE
    assert outcome.disposition == "PROCEED", outcome.findings
    exercise = outcome.artifact["plan"]["phases"][0]["exercises"][0]
    assert exercise["origin"] == "registry", exercise
    assert str(exercise.get("exercise_id") or "").startswith("BENCH-EX-"), exercise
    assert EXERCISE in outcome.artifact["exercise_drafts"], "the refused registry exercise is the doctor's draft"
    assert EXERCISE not in outcome.repaired_paths
    assert any(f.get("kind") == "exercise_awaiting_doctor" for f in outcome.findings), outcome.findings


def test_a_refused_exercise_beside_an_untranslated_registry_row_is_a_draft_not_a_lost_plan(monkeypatch):
    """Was: a repair to an untranslated registry row is a draft, not a lost plan."""
    original = bench_fixtures.bench_pool

    def pool_with_an_untranslated_row(size):
        rows = original(size)
        # The last offered row has no stored Uzbek name: the registry cannot
        # name it in the plan language, so nothing may bind it there.
        rows[-1] = replace(rows[-1], display_name_uz=None, display_name_uz_latn=None)
        return rows

    monkeypatch.setattr(bench_fixtures, "bench_pool", pool_with_an_untranslated_row)
    untranslated = f"BENCH-EX-{len(pool_with_an_untranslated_row(24)) - 1:04d}"

    outcome, provider = run_in("uz", {**candidate_hooks.HOOKS, "verify_complete_artifact": _refuse_exercise()})
    assert [c.stage for c in provider.calls] == THREE
    assert outcome.failure != "registry_binding_missing", outcome.findings
    assert outcome.disposition == "PROCEED", outcome.findings
    exercise = outcome.artifact["plan"]["phases"][0]["exercises"][0]
    assert exercise["origin"] == "registry" and exercise["exercise_id"] != untranslated, exercise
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
