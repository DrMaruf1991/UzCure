"""Root L1: the AUTHOR answer's four-language texts are required and measured; nothing translates outside the three calls.

STAGING (2026-10-10, engine 61743d54, jobs 092c21f0 hip uz, 8b29f360 TKA ru,
bdd24020 stroke uz-cyrl, 100cedf4 ARDS en): the author wire offered
`presentation_texts` as anyOf[array, null]; 3 of 4 answers omitted it and the
4th listed 10 disclosure texts. 0 of 78-129 plan texts per job had a
translation, ru/uz/uz-cyrl were stored UNVERIFIED "translation_missing", the
job was `succeeded`, nothing recorded that the author had omitted them, and a
refresh was refused (GENERATED_MASTER): PRESENTATION_NOT_READY with resolution
`job_state` and no action anywhere.

Invariants:
1. the author wire makes every presented plan text four texts {en, ru, uz,
   uz_cyrl} (owner 2026-10-12, staging 78dc2e0b: the REQUIRED free list carried 8
   texts for 105 presented paths), so an answer missing a language for any text
   is not wire-valid; the free list is not sent;
2. the server measures the answer's coverage of the master's authored English
   (registry texts and declared untranslated terms excluded) and records it;
3. an incomplete answer never makes a fourth call, never presents English (or
   nothing) as another language, and is recorded incomplete (never a four-
   language success). OWNER (2026-10-11, restated): the engine is English
   master with exactly three calls and the AUTHOR writes all four languages in
   the same request - never a separate translation call. A generated master is
   therefore never refreshed (GENERATED_MASTER); the root is the REQUIRED field
   on the strict wire (1), not a later translation.

The local fixture can still produce the retired omissions
(FixtureLLMProvider(presentation_texts="omitted"/"partial")): on the
four-language wire they are refused as wire-invalid, never presented.
"""

from __future__ import annotations

import asyncio
from copy import deepcopy

import pytest

from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.application.generation_completion import generation_completion
from app.features.plan_generation.application.llm_functions import (
    GROUNDED_REHAB_PLAN_SCHEMA, answer_schema_violations, presentation_text_entry_schema,
    with_four_language_texts,
)
from app.features.plan_generation.application.presentation_refresh_eligibility import (
    GENERATED_MASTER, refresh_refusal,
)
from app.features.plan_generation.infrastructure.fixture_provider import (
    FixtureEvidenceRetriever, FixtureLLMProvider,
)
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchExerciseRepo, bench_pool

THREE = ["assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"]
CASE = "Adult after right knee surgery. Walking with a frame and clinically stable."


# ── 1. the wire contract ─────────────────────────────────────────────────


def _legacy_wire():
    """The L1 contract staging ran (513e06e): a REQUIRED free presentation_texts list."""
    schema = deepcopy(GROUNDED_REHAB_PLAN_SCHEMA)
    schema["properties"]["presentation_texts"] = {"type": "array", "maxItems": 600,
                                                  "items": presentation_text_entry_schema()}
    schema["required"] = [*schema["required"], "presentation_texts"]
    return schema


def test_the_author_wire_sends_four_texts_per_leaf_and_no_free_list():
    schema = with_four_language_texts(GROUNDED_REHAB_PLAN_SCHEMA)
    assert "presentation_texts" not in schema["properties"]
    assert "presentation_texts" not in schema["required"]
    goal = schema["properties"]["plan"]["properties"]["phases"]["items"]["properties"]["goal"]
    branch = goal["anyOf"][0] if "anyOf" in goal else goal
    assert branch["required"] == ["en", "ru", "uz", "uz_cyrl"]


def test_an_answer_without_its_translations_is_not_wire_valid():
    """The staging answer shape (8 of 105 texts translated) is admitted by the L1
    wire and refused by the four-language wire."""
    from app.features.plan_generation.infrastructure.fixture_provider import four_language_wire_answer, fixture_translation
    from tests.bench.candidate_hooks import delivered_plan

    plan = delivered_plan([None], language="en")
    answer = {"contract_version": "x", "policy_version": "x", "target_language": "en", "plan": plan,
              "statements": [{"claim_path": "phases.0.goal", "text": "t", "support_state": "SUPPORTED",
                              "provenance": {"channel": "DERIVED_STRUCTURE"}}],
              "presentation_texts": []}
    legacy = _legacy_wire()
    assert not [v for v in answer_schema_violations("author_grounded_rehabilitation_plan", answer, legacy)
                if "presentation_texts" in v or "plan" in v.split(":")[0]], "the L1 wire admitted it"
    four = with_four_language_texts(GROUNDED_REHAB_PLAN_SCHEMA)
    english_only = {k: v for k, v in answer.items() if k != "presentation_texts"}
    assert answer_schema_violations("author_grounded_rehabilitation_plan", english_only, four)
    wrapped = four_language_wire_answer(deepcopy(answer), four, fixture_translation)
    for mode in ("omitted", "partial"):
        damaged = four_language_wire_answer(deepcopy(answer), four, fixture_translation, mode=mode)
        assert answer_schema_violations("author_grounded_rehabilitation_plan", damaged, four), mode
    assert not [v for v in answer_schema_violations("author_grounded_rehabilitation_plan", wrapped, four)
                if v.split(":")[0].startswith("plan")]


def test_a_recorded_answer_is_graded_against_its_own_recorded_schema():
    """History: a checkpoint/receipt replays with the schema recorded beside it,
    so an answer recorded under an earlier contract still loads."""
    recorded_schema = _legacy_wire()
    recorded_schema["required"] = [k for k in recorded_schema["required"] if k != "presentation_texts"]
    answer = {"plan": {}, "statements": []}
    assert not any("presentation_texts" in str(v) for v in
                   answer_schema_violations("author_grounded_rehabilitation_plan", answer, recorded_schema))


# ── 2. the server's coverage check ───────────────────────────────────────

PLAN = {"untranslated_terms": ["INR"],
        "reassessment": ["Walk 20 metres twice a day.", "INR"],
        "phases": [{"goal": "Rise safely.", "exercises": [
            {"exercise_id": None, "need_id": "n1", "sets": 2, "reps": 8,
             "notes": "Stop if the left knee hurts."}]}]}


def _pairs(texts, languages=("ru", "uz", "uz-cyrl")):
    from app.features.plan_generation.infrastructure.fixture_provider import fixture_translation
    return {text: {lang: fixture_translation(text, lang) for lang in languages} for text in texts}


def test_coverage_counts_every_authored_text_except_declared_terms():
    master = p.make_master(deepcopy(PLAN))
    needed = sorted(set(p._authored_texts(master).values()) - {"INR"})
    assert p.presentation_coverage(master, {}) == {
        "texts": len(needed), "missing": {"ru": len(needed), "uz": len(needed), "uz-cyrl": len(needed)},
        "complete": False}
    assert p.presentation_coverage(master, _pairs(needed))["complete"] is True
    partial = p.presentation_coverage(master, _pairs(needed, ("ru", "uz")))
    assert partial["missing"] == {"ru": 0, "uz": 0, "uz-cyrl": len(needed)} and not partial["complete"]


def test_a_declared_untranslated_term_is_its_own_presentation():
    master = p.make_master(deepcopy(PLAN))
    needed = sorted(set(p._authored_texts(master).values()) - {"INR"})
    pairs = _pairs(needed)
    fidelity = {text: {lang: True for lang in p.LANGUAGES[1:]} for text in needed}
    views = p.derive_presentations(master=master, requested="ru", pairs=pairs, fidelity=fidelity)
    for lang in p.LANGUAGES[1:]:
        assert views["presentations"][lang]["state"] == "READY", views["presentations"][lang]
        assert views["presentations"][lang]["text_by_path"]["reassessment.1"] == "INR"


# ── 3. the pipeline, offline, with complete / partial / omitted answers ───


def _generate(mode: str, requested: str = "ru"):
    provider = FixtureLLMProvider(presentation_texts=mode)

    async def no_sleep(_):
        pass

    pipeline = CandidatePipeline(
        llm=CandidateRecoveryProvider(provider, sleep=no_sleep),
        evidence_retriever=FixtureEvidenceRetriever(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    outcome = asyncio.run(pipeline.run(
        case_text=CASE, target_language=requested, source_ids=["case_history"],
        presentation_contract_version=p.MASTER_CONTRACT,
    ))
    assert outcome.artifact is not None, (outcome.disposition, outcome.findings[-3:])
    return outcome, provider


def _states(outcome):
    return {lang: row["state"] for lang, row in outcome.artifact["plan_presentations"]["presentations"].items()}


def test_a_complete_answer_gives_four_ready_presentations_with_identical_canonical_values():
    outcome, provider = _generate("complete", "uz-cyrl")
    assert [call["stage"] for call in provider.calls] == THREE
    views = outcome.artifact["plan_presentations"]
    assert _states(outcome) == dict.fromkeys(p.LANGUAGES, "READY")
    assert views["author_coverage"]["complete"] is True and views["author_coverage"]["texts"] > 0
    assert views["displayed_language"] == "uz-cyrl"
    master = outcome.artifact["clinical_master"]
    english = p.materialize_presentation(master, views["presentations"]["en"], expected_language="en")
    for lang in p.LANGUAGES[1:]:
        body = p.materialize_presentation(master, views["presentations"][lang], expected_language=lang)
        for pi, phase in enumerate(body["phases"]):
            for ei, exercise in enumerate(phase["exercises"]):
                source = english["phases"][pi]["exercises"][ei]
                for key in ("exercise_id", "sets", "reps", "side", "hold_seconds", "rest_seconds"):
                    assert exercise.get(key) == source.get(key), (lang, key)
    assert generation_completion({"__meta": {"artifact": outcome.artifact}, **outcome.artifact["plan"]})[
        "state"] == "complete"


@pytest.mark.parametrize("mode", ["omitted", "partial"])
def test_an_incomplete_answer_is_refused_by_the_wire_and_never_presented(mode):
    """The retired omission cannot pass the four-language wire: the answer is
    refused at the boundary (no artifact, nothing presented as another
    language) and no fourth call is bought."""
    provider = FixtureLLMProvider(presentation_texts=mode)

    async def no_sleep(_):
        pass

    pipeline = CandidatePipeline(
        llm=CandidateRecoveryProvider(provider, sleep=no_sleep),
        evidence_retriever=FixtureEvidenceRetriever(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    outcome = asyncio.run(pipeline.run(
        case_text=CASE, target_language="ru", source_ids=["case_history"],
        presentation_contract_version=p.MASTER_CONTRACT,
    ))
    assert [call["stage"] for call in provider.calls] == THREE[:2]
    assert outcome.disposition == "TECHNICAL_FAILURE" and outcome.failure == "invalid_json"
    # The doctor receives a draft with no authored content; no author translation is presented.
    assert (outcome.artifact or {}).get("delivery") == "DOCTOR_DRAFT"
    rows = ((outcome.artifact or {}).get("plan_presentations") or {}).get("presentations") or {}
    assert all(rows[lang].get("reason") != p.AUTHOR_TRANSLATED_REASON for lang in rows)


def test_a_doctor_drafts_own_master_still_waits_for_the_doctors_edit():
    outcome, _ = _generate("complete", "ru")
    artifact = deepcopy(outcome.artifact)
    # A locale the verifier did not confirm (the one way a generated master is
    # still incomplete on the four-language wire).
    artifact["plan_presentations"]["presentations"]["ru"].update(
        state="UNVERIFIED", reason="semantic_fidelity_not_verified", text_by_path={})
    from app.features.plan_generation.application.doctor_draft import DOCTOR_DRAFT_DELIVERY
    artifact["delivery"] = DOCTOR_DRAFT_DELIVERY
    assert refresh_refusal({"__meta": {"artifact": artifact}}, job_current=True) == GENERATED_MASTER


def test_the_fixture_presentation_mode_is_validated():
    with pytest.raises(ValueError):
        FixtureLLMProvider(presentation_texts="sometimes")
