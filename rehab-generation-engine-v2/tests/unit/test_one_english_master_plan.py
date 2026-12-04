"""One clinical decision artifact must feed presentation languages; fixture only."""

import asyncio
import json
import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider


@pytest.mark.parametrize("requested", ["en", "ru", "uz", "uz-cyrl"])
def test_presentation_does_not_change_the_language_of_clinical_authorship(monkeypatch, requested):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    author_languages = []

    def author(req, value):
        author_languages.append(json.loads(req.user_message)["target_language"])
        return candidate_hooks.author(req, value)

    provider = SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS,
                                           "author_grounded_rehabilitation_plan": author})

    async def no_sleep(_):
        pass

    pipe = CandidatePipeline(
        llm=CandidateRecoveryProvider(provider, sleep=no_sleep),
        evidence_retriever=BenchEvidence(), exercise_repo=BenchExerciseRepo(),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench",
    )
    outcome = asyncio.run(pipe.run(
        case_text="Adult after knee surgery. Walking with a frame and clinically stable.",
        target_language=requested, source_ids=["case_history"],
        presentation_contract_version="clinical_master/1",
    ))
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    assert author_languages == ["en"]
    assert outcome.artifact["clinical_master"]["language"] == "en"
    from app.features.plan_generation.infrastructure.candidate_checkpoint import candidate_contract_hash
    assert outcome.artifact["candidate_contract_hash"] == candidate_contract_hash()
    assert outcome.artifact["target_language"] == "en"
    assert outcome.artifact["plan_presentations"]["requested_language"] == requested
    from app.features.plan_generation.application.candidate_runner import to_generation_outcome
    delivered = to_generation_outcome(outcome, requested)
    # The requested view is shown only when it is READY: every text passed the
    # deterministic checks and VERIFY confirmed it equivalent to the master in
    # the same three calls (plan_presentations.derive_presentations). Otherwise
    # the English master is shown, never an unconfirmed translation.
    row = outcome.artifact["plan_presentations"]["presentations"][requested]
    assert delivered.plan.output_language == (requested if row["state"] == "READY" else "en")
    if requested != "en" and row["state"] == "READY":
        assert row["reason"] in {"author_translated_verifier_confirmed", "stored_registry_locale"}
    from app.features.plan_generation.application.pipeline.plan_body import artifact_signature
    assert outcome.artifact["artifact_signature"] == artifact_signature(outcome.artifact)


@pytest.mark.parametrize("vote", ["refused", "omitted"])
def test_a_language_verify_did_not_confirm_is_never_shown(monkeypatch, vote):
    """Independent oracle for the READY rule (Codex/Astra audit, 2026-10-09):
    the test above reads the row's own state, so it could not catch a wrong
    READY. Here VERIFY refuses, or omits, Russian fidelity for every sentence.
    Russian must not be READY and a Russian request is shown the English
    master; Uzbek, which VERIFY confirmed, stays READY."""
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value.get("presentation_fidelity") or []:  # S8 wire: one row per ID
            if vote == "refused":
                row["ru"] = False
            else:
                row.pop("ru", None)
        return value

    provider = SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, "verify_complete_artifact": verify})

    async def no_sleep(_):
        pass

    pipe = CandidatePipeline(
        llm=CandidateRecoveryProvider(provider, sleep=no_sleep),
        evidence_retriever=BenchEvidence(), exercise_repo=BenchExerciseRepo(),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench",
    )
    outcome = asyncio.run(pipe.run(
        case_text="Adult after knee surgery. Walking with a frame and clinically stable.",
        target_language="ru", source_ids=["case_history"],
        presentation_contract_version="clinical_master/1",
    ))
    if vote == "omitted":
        # A missing boolean breaks VERIFY's required wire schema: the whole
        # answer is refused and the run ends as a doctor draft holding no
        # authored content (its READY rows are the server's typed notice only).
        from tests.never_fail_support import no_authored_content

        assert no_authored_content(outcome.artifact)
        assert outcome.presentation_fidelity == {}
        return
    rows = outcome.artifact["plan_presentations"]["presentations"]
    if vote == "refused":
        # candidate 44 (Fable C41): every authored Russian sentence the verifier refused is HELD
        # by name and the language is delivered with them marked; the reviewed registry texts
        # are presented by their identity with the verifier's dissent recorded. No sentence the
        # verifier refused is presented as text.
        assert rows["ru"]["state"] == "READY" and rows["ru"]["reason"] == "author_translated_sentences_held", rows["ru"]
        assert rows["ru"]["held_paths"] and all(path in rows["ru"]["text_by_path"] for path in rows["ru"]["held_paths"]), "held sentences are delivered marked"
        assert rows["ru"].get("reviewed_text_disputed")
    else:
        # an omitted judgement is not a refusal: the sentence stays unjudged and the language closes
        assert rows["ru"]["state"] != "READY" and not rows["ru"].get("text_by_path")
    assert rows["uz"]["state"] == "READY"
    from app.features.plan_generation.application.candidate_runner import to_generation_outcome
    if vote != "refused":
        assert to_generation_outcome(outcome, "ru").plan.output_language == "en"
