"""One field in another script never fails a plan, and never leaves it (root 4.3, P6).

Was (A-CLIN-4 / RC-06): a Cyrillic-ratio detector scored every prose leaf, the
server injected a LANGUAGE_MEANING_ERROR verdict for each it flagged, and the
delivery step withheld the leaf (a required value delivered empty "for the
doctor to write"). P6 (owner, 2026-10-11): language is recognised by the LLM,
never by a regex or character detector. The verifier judges the plan and every
presented translation (presentation_fidelity); a leaf leaves the plan only on
its verdict or an integrity fault. tests/unit/test_no_script_detector_removes_plan_content.py
holds the delivery invariant; these hold the behaviour around it.
"""

from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.infrastructure.fixture_provider import (
    FIXTURE_PROSE,
    script_for_language,
)
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider

CASE_RU = "Взрослый после операции на колене. Ходит с ходунками, клинически стабилен."


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _run(hooks, language="ru", case=CASE_RU):
    provider = SchemaDrivenProvider(hooks=hooks, word=script_for_language(language))

    async def no_sleep(_):
        pass

    pipeline = CandidatePipeline(
        llm=CandidateRecoveryProvider(provider, sleep=no_sleep),
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    outcome = asyncio.run(
        pipeline.run(case_text=case, target_language=language, source_ids=["case_history"])
    )
    return outcome, provider


def _author_with(mutate):
    def author(req, value):
        value = candidate_hooks.author(req, value)
        mutate(value)
        return value

    return {**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author}


def test_a_value_in_another_script_is_delivered_as_authored_and_the_plan_proceeds():
    hooks = _author_with(lambda value: value["plan"]["phases"][0].update(goal="reduce pain"))
    outcome, provider = _run(hooks)
    assert outcome.disposition == "PROCEED"
    assert "phases.0.goal" not in outcome.withheld_paths
    assert outcome.artifact["plan"]["phases"][0]["goal"] == "reduce pain"
    assert [call.stage for call in provider.calls] == [
        "assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"]


def test_a_wrong_language_tag_on_a_plan_in_the_right_script_does_not_fail_it():
    outcome, _ = _run(_author_with(lambda value: value.update(target_language="en")))
    assert outcome.disposition == "PROCEED"
    assert any(f.get("kind") == "declared_language_mismatch" for f in outcome.findings)


def test_an_offered_registry_exercise_is_not_judged_by_the_name_the_server_replaces():
    def english_registry_name(value):
        for exercise in value["plan"]["phases"][0]["exercises"]:
            if exercise.get("exercise_id"):
                exercise["name"] = "Bench exercise 0"  # the offered canonical name

    outcome, provider = _run(_author_with(english_registry_name))
    assert outcome.disposition == "PROCEED"
    assert not any(path.startswith("phases.0.exercises") for path in outcome.withheld_paths)
    assert not any(call.stage == "repair_rejected_artifact_paths" for call in provider.calls)
    assert outcome.artifact["plan"]["phases"][0]["exercises"]


def _verify_with(path, *rows):
    """The verifier, answering `path` with `rows` instead of SUPPORTED."""

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        answered = [row for row in value["verdicts"] if row["claim_path"] == path]
        value["verdicts"] = [row for row in value["verdicts"] if row["claim_path"] != path] + [
            {**answered[0], **row} for row in rows if answered
        ]
        return value

    return verify


def test_the_verifiers_own_language_refusal_withholds_the_leaf_with_its_own_reason():
    """Language correctness is VERIFY's judgement: its refusal is the record, unchanged."""
    hooks = _author_with(lambda value: value["plan"].update(reassessment=["review at two weeks"]))
    refused = {"verdict": "LANGUAGE_MEANING_ERROR", "repairable": False, "reason_codes": ["NOT_IN_PLAN_LANGUAGE"]}
    outcome, provider = _run({**hooks, "verify_complete_artifact": _verify_with("reassessment", refused)})
    rows = [row for row in outcome.artifact["verdicts"] if row["claim_path"] == "reassessment"]
    assert [row["reason_codes"] for row in rows] == [["NOT_IN_PLAN_LANGUAGE"]]  # no server code appended
    assert "reassessment" in outcome.withheld_paths and outcome.artifact["plan"]["reassessment"] == []
    assert outcome.withheld_reasons["reassessment"] != "language:WRONG_OUTPUT_SCRIPT"
    assert outcome.disposition == "PROCEED"
    assert not any(call.stage == "repair_rejected_artifact_paths" for call in provider.calls)


def test_a_refusal_beside_a_supported_row_for_the_same_leaf_is_never_replaced():
    hooks = _author_with(lambda value: value["plan"].update(reassessment=["review at two weeks"]))
    contradicted = {"verdict": "CONTRADICTED", "repairable": False, "reason_codes": ["X"]}
    outcome, _ = _run(
        {
            **hooks,
            "verify_complete_artifact": _verify_with(
                "reassessment", {"verdict": "SUPPORTED"}, contradicted
            ),
        }
    )
    rows = [row for row in outcome.artifact["verdicts"] if row["claim_path"] == "reassessment"]
    # Both rows are kept; their order is the server's canonical order, not the
    # order the verifier wrote them in (ledger LM-11).
    assert sorted(row["verdict"] for row in rows) == ["CONTRADICTED", "SUPPORTED"]
