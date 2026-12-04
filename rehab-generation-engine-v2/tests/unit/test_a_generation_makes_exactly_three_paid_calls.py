"""OWNER CONTRACT (2026-10-09): a rehab plan generation makes EXACTLY THREE paid
LLM calls - ASSESS, AUTHOR, VERIFY. No continuation, no second verification
batch, no repair or recheck, no per-language translation or check, no retry.

The four presentations are derived from those three calls and the registry's
reviewed four-language texts. Fixture provider only; nothing is dispatched.
"""

import asyncio
import json
from collections import Counter

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider

THREE = Counter({"assess_patient_context": 1, "author_grounded_rehabilitation_plan": 1,
                 "verify_complete_artifact": 1})


class Counting:
    def __init__(self, inner):
        self.inner, self.stages = inner, []

    async def call_with_tool(self, request):
        self.stages.append(request.generation_stage)
        return await self.inner.call_with_tool(request)

    def __getattr__(self, name):
        return getattr(self.inner, name)


def _run(requested, statements=12, hooks=None):
    provider = Counting(SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, **(hooks or {})}))

    async def no_sleep(_):
        pass

    pipe = CandidatePipeline(
        llm=CandidateRecoveryProvider(provider, sleep=no_sleep),
        evidence_retriever=BenchEvidence(), exercise_repo=BenchExerciseRepo(),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench",
    )
    outcome = asyncio.run(pipe.run(
        case_text="Adult after right knee surgery. Walking with a frame and clinically stable. No pain at rest.",
        target_language=requested, source_ids=["case_history"],
        presentation_contract_version="clinical_master/1",
    ))
    return outcome, provider.stages


@pytest.mark.parametrize("requested", ["en", "ru", "uz", "uz-cyrl"])
def test_a_generation_in_any_language_makes_exactly_assess_author_verify(monkeypatch, requested):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    outcome, stages = _run(requested)
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    assert Counter(stages) == THREE, stages
    assert stages == ["assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"]


def test_a_plan_too_large_for_one_verification_is_still_one_verification(monkeypatch):
    """More claims than one former batch: one call, never a second batch."""
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 130)
    outcome, stages = _run("uz-cyrl")
    assert Counter(stages) <= THREE, stages
    assert stages.count("verify_complete_artifact") <= 1


def _states(outcome):
    rows = outcome.artifact["plan_presentations"]["presentations"]
    return {language: (row["state"], row["reason"]) for language, row in rows.items()}


def test_the_four_presentations_come_from_the_author_and_verifier_answers(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    outcome, stages = _run("uz-cyrl")
    assert Counter(stages) == THREE, stages
    states = _states(outcome)
    assert {language: state for language, (state, _) in states.items()} == {
        "en": "READY", "ru": "READY", "uz": "READY", "uz-cyrl": "READY"}, states
    from app.features.plan_generation.application.plan_presentations import materialize_presentation
    master = outcome.artifact["clinical_master"]
    views = outcome.artifact["plan_presentations"]
    assert views["displayed_language"] == "uz-cyrl"
    for language in ("ru", "uz", "uz-cyrl"):
        body = materialize_presentation(master, views["presentations"][language], expected_language=language)
        # Every clinical value of the master is the master's own in every language.
        assert body["phases"][0]["exercises"][0]["sets"] == master["plan"]["phases"][0]["exercises"][0]["sets"]


def test_a_translation_the_verifier_refuses_is_never_presented(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)

    def refuse_russian(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value.get("presentation_fidelity") or []:  # S8 wire: one row per ID
            row["ru"] = False
        return value

    outcome, stages = _run("ru", hooks={"verify_complete_artifact": refuse_russian})
    assert Counter(stages) == THREE, stages
    states = _states(outcome)
    # Every authored Russian sentence the verifier refused is HELD by name and the language
    # is delivered with them marked (HELD_SENTENCES_REASON); the reviewed registry texts are
    # presented by their registry identity (candidate 44) with the verifier's dissent recorded.
    row = outcome.artifact["plan_presentations"]["presentations"]["ru"]
    assert states["ru"] == ("READY", "author_translated_sentences_held"), states
    assert row["held_paths"] and all(path in row["text_by_path"] for path in row["held_paths"]), "held sentences are delivered marked"
    assert row.get("reviewed_text_disputed"), row
    assert states["uz"][0] == states["uz-cyrl"][0] == "READY", states


def test_a_translation_that_changes_a_number_is_never_presented_even_if_confirmed(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)

    def drift(req, value):
        # The hook's translations are sent as each leaf's four texts at the
        # schema double's boundary (four_language_wire_answer).
        value = candidate_hooks.author(req, value)
        value["presentation_texts"] = candidate_hooks.presentation_texts_for(value)
        for row in value["presentation_texts"]:
            row["uz"] = row["uz"] + " 99"
        return value

    outcome, stages = _run("uz", hooks={"author_grounded_rehabilitation_plan": drift})
    assert Counter(stages) == THREE, stages
    assert _states(outcome)["uz"][0] == "UNVERIFIED"


def test_an_answer_without_translations_is_refused_at_the_wire_and_buys_nothing(monkeypatch):
    """Was: presents English only. On the four-language AUTHOR wire (owner, 2026-10-12)
    an answer that leaves the translations out is not wire-valid: it is refused at
    the boundary, nothing is presented as another language, and no further call is
    bought (no translation call, no VERIFY of a refused answer)."""
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)

    def silent(req, value):
        value = candidate_hooks.author(req, value)
        value["presentation_texts"] = [{"en": row["en"], "ru": "", "uz": "", "uz_cyrl": ""}
                                       for row in candidate_hooks.presentation_texts_for(value)]
        return value

    outcome, stages = _run("ru", hooks={"author_grounded_rehabilitation_plan": silent})
    assert Counter(stages) == Counter({"assess_patient_context": 1, "author_grounded_rehabilitation_plan": 1}), stages
    assert outcome.disposition == "TECHNICAL_FAILURE" and outcome.failure == "invalid_json"
    rows = ((outcome.artifact or {}).get("plan_presentations") or {}).get("presentations") or {}
    assert all(row.get("reason") != "author_translated_verifier_confirmed" for row in rows.values())


def test_the_case_sources_language_is_signed_into_the_artifact_from_the_same_three_calls(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)

    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        value["source_languages"] = [{"source_id": "case_history", "language": "en"}]
        return value

    outcome, stages = _run("uz-cyrl", hooks={"assess_patient_context": assess})
    assert Counter(stages) == THREE, stages
    recorded = outcome.artifact["case_input"]["sources"]["case_history"]
    assert recorded["language"] == "en" and recorded["observed_script"] == "latin" and recorded["script_agrees"]
    from app.features.plan_generation.application.pipeline.plan_body import artifact_signature
    assert outcome.artifact["artifact_signature"] == artifact_signature(outcome.artifact)


# ── R7: reviewed registry texts are judged in the same VERIFY call ─────────


def test_a_reviewed_registry_text_is_judged_in_the_one_verify_call(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    sent = []

    def capture(req, value):
        sent.append(json.loads(req.user_message)["shared_context"].get("presentation_texts") or [])
        return candidate_hooks.verify(req, value)

    outcome, stages = _run("ru", hooks={"verify_complete_artifact": capture})
    assert Counter(stages) == THREE, stages
    judged = {row["en"]: row for row in sent[0]}
    master = outcome.artifact["clinical_master"]
    bound = [b for b in master["registry_text_bindings"].values() if b["state"] == "BOUND"]
    assert bound
    for binding in bound:
        texts = binding["text_by_language"]
        assert judged[texts["en"]]["ru"] == texts["ru"] and judged[texts["en"]]["uz_cyrl"] == texts["uz-cyrl"]
    assert outcome.artifact["plan_presentations"]["presentations"]["ru"]["registry_verified"]


def test_a_registry_text_the_verifier_refuses_is_never_presented(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)

    def refuse_registry_uz(req, value):
        value = candidate_hooks.verify(req, value)
        rows = json.loads(req.user_message)["shared_context"].get("presentation_texts") or []
        for row in rows:
            if row["en"].startswith("Perform bench exercise"):
                next(r for r in value["presentation_fidelity"] if r["id"] == row["id"])["uz"] = False
        return value

    outcome, stages = _run("uz", hooks={"verify_complete_artifact": refuse_registry_uz})
    assert Counter(stages) == THREE, stages
    row = outcome.artifact["plan_presentations"]["presentations"]["uz"]
    # candidate 44: a reviewed registry text is presented by its identity; the verifier's
    # dissent is recorded on the row, it does not close the language
    assert row["state"] == "READY", row
    assert row.get("reviewed_text_disputed"), row
    assert all(d["judged_by"] == "verifier" for d in row["reviewed_text_disputed"])
    assert outcome.artifact["plan_presentations"]["presentations"]["ru"]["state"] == "READY"
