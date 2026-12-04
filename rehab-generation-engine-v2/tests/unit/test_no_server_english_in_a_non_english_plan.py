"""No server-authored English sentence, and no machine code as prose, in a non-English view (T3).

Live staging (staging-probes/T3-SERVER-ENGLISH/before.txt), GET ?presentation_language=ru|uz|uz-cyrl on
hip 092c21f0, tka 8b29f360, stroke bdd24020, ards 100cedf4: the source-preparation notice ("For privacy,
potentially identifying source text was withheld..."), the exercise-draft reason ("This exercise was not
independently supported as written...") and finding details such as "the gate graded this case HOLD; the
plan is generated for the doctor with review state ACUTE_ACTIVATION_REVIEW" and "2 acute finding(s)
unresolved ... unresolved acute signals: postoperative_wound_inflammation" were English in every view.

Two causes: (1) the read projection worded the server's sentences in the DISPLAYED plan language, which
falls back to the English master whenever a presentation is not ready, instead of the language the reader
asked for; (2) the gate's and the withholding steps' codes had no catalogue entry, so their English
f-strings, codes inside, were served as written. Binding rule: no LLM call and no translation call; the
server words its own sentences from a deterministic four-language catalogue.
"""

from __future__ import annotations

import asyncio
import re

import pytest

from app.features.plan_generation.application.review_localization import (
    _LANGUAGES,
    _TEXT,
    finding_detail,
    localized_review_result,
)

# The codes measured on the four staging jobs, every rule kind the case-safety gate emits, and every
# step that withholds content: each is worded by the server, never served as its stored English.
SERVER_CODES = (
    "CLINICAL_SAFETY_REVIEW", "ACUTE_SIGNAL_PRESENT", "ACUTE_RISK_UNRESOLVED", "REQUIRED_FACT_MISSING",
    "FACT_CONTRADICTION", "MODEL_PROPOSED_DISPOSITION", "EVIDENCE_NOT_VERIFIED", "REGISTRY_ID_INVALID",
    "FACT_SUPERSEDED_BY_CLINICIAN", "FACT_INTERNALLY_INCONSISTENT_SOURCE", "PRIVACY_FIELD_QUARANTINED",
    "PRIVACY_FIELD_NOT_ALLOWED", "PRIVACY_RESIDUAL_IDENTIFIER", "UNVERIFIED_CLAIMS_WITHHELD",
    "UNREPAIRABLE_CLAIMS_WITHHELD", "UNVERIFIABLE_FACTS_WITHHELD", "FACT_SOURCE_QUOTE_INVALID",
    "FACT_SOURCE_QUOTE_ALIGNED", "VERIFIER_OMITTED_CLAIM", "DECLARED_LANGUAGE_MISMATCH",
    "MIXED_SCRIPT_WORDS_REPAIRED", "PHASE_REPEAT_WITHOUT_PROGRESSION", "SOURCE_PREPARATION_REDACTION",
    "EXERCISE_AWAITING_DOCTOR",
)
_CODE_TOKEN = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b|\b[a-z]+(?:_[a-z0-9]+)+\b")
_PLACEHOLDER = re.compile(r"\{[a-z_]+\}")  # a number the server fills in, never shown as written


def test_the_policy_rule_kinds_are_all_worded():
    from app.features.plan_generation.domain.review_gate import CASE_SAFETY_CODES
    from app.features.plan_generation.policy.bundle import RULE_KINDS

    assert set(RULE_KINDS) | set(CASE_SAFETY_CODES) <= set(_TEXT)


@pytest.mark.parametrize("code", SERVER_CODES)
def test_every_server_code_has_four_distinct_sentences_without_a_machine_code(code):
    sentences = _TEXT[code]
    assert len(sentences) == len(_LANGUAGES) and all(s.strip() for s in sentences)
    assert len(set(sentences)) == len(sentences), "a language must not repeat another's sentence"
    for sentence in sentences:
        assert not _CODE_TOKEN.search(sentence), (code, sentence)


def test_the_catalogue_never_puts_a_machine_code_in_prose():
    offenders = [(code, lang) for code, sentences in _TEXT.items()
                 for lang, sentence in zip(_LANGUAGES, sentences)
                 if _CODE_TOKEN.search(_PLACEHOLDER.sub("", sentence))]
    assert offenders == []


def _stored(language="en"):
    """A stored result as staging holds it: English details written at emission."""
    english = {
        "CLINICAL_SAFETY_REVIEW": "the gate graded this case HOLD; the plan is generated for the doctor with review "
                                  "state ACUTE_ACTIVATION_REVIEW",
        "ACUTE_SIGNAL_PRESENT": "state PRESENT; policy requires HOLD",
        "ACUTE_RISK_UNRESOLVED": "2 acute finding(s) unresolved: resolve with the clinician, do not spend — "
                                 "unresolved acute signals: postoperative_wound_inflammation",
        "MODEL_PROPOSED_DISPOSITION": "Rehabilitation exercise is held because the case documents current exertional "
                                      "desaturation.",
        "REQUIRED_FACT_MISSING": "1 required fact(s) missing: reconcile, do not spend — missing: oxygen at rest",
        "UNVERIFIED_CLAIMS_WITHHELD": "These claims were not supported by verification and were withheld from the plan.",
    }
    return {
        "output_language": language,
        "findings": [{"finding_id": f"f{i}", "code": code, "detail": text, "message_key": f"finding.{code}"}
                     for i, (code, text) in enumerate(english.items())],
        "__meta": {
            "safety": {"source_preparation_notices": [
                {"code": "SOURCE_PREPARATION_REDACTION", "detail": "For privacy, potentially identifying source text "
                 "was withheld from AI processing, and the plan was prepared without it."}]},
            "artifact": {"exercise_drafts": {"phases.1.exercises.2": {
                "reason": "verify:UNSUPPORTED",
                "reason_detail": "This exercise was not independently supported as written."}}},
        },
    }


@pytest.mark.parametrize("reader", ["ru", "uz", "uz-cyrl"])
def test_the_reader_reads_the_servers_sentences_in_their_language_even_over_the_english_master(reader):
    """The plan body fell back to the English master (output_language "en"): the server's own
    sentences still follow the reader's language, from the catalogue."""
    index = _LANGUAGES.index(reader)
    view = localized_review_result(_stored("en"), reader)
    for row in view["findings"]:
        assert row["detail"] == _TEXT[row["code"]][index], row["code"]
        assert row["detail_language"] == reader
    [notice] = view["__meta"]["safety"]["source_preparation_notices"]
    assert notice["detail"] == _TEXT["SOURCE_PREPARATION_REDACTION"][index]
    [draft] = view["__meta"]["artifact"]["exercise_drafts"].values()
    assert draft["reason_detail"] == _TEXT["EXERCISE_AWAITING_DOCTOR"][index]


def test_without_a_reader_language_the_plans_own_language_still_applies():
    view = localized_review_result(_stored("ru"))
    assert {row["detail_language"] for row in view["findings"]} == {"ru"}


def test_every_finding_of_a_held_generation_is_worded_by_the_server(monkeypatch):
    """End to end (bench provider, three calls): ASSESS records a current acute finding, the gate
    holds, the plan is generated for review; every finding the doctor reads in Russian is a catalogue
    sentence (a code with no entry would be served in its stored English)."""
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
    from app.features.plan_generation.application.candidate_runner import to_generation_outcome
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench import candidate_hooks
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
    from tests.bench.schema_double import SchemaDrivenProvider

    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)

    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        value["current_acute_status"] = "CURRENT_UNRESOLVED"
        value["acute_findings"] = [{"rule_id": "current_orthostatic_dizziness", "state": "PRESENT",
                                    "currency": "CURRENT_UNRESOLVED", "source_ids": ["case_history"],
                                    "missing_information": [], "hold_details": None}]
        return value

    async def no_sleep(_):
        pass

    pipe = CandidatePipeline(
        llm=CandidateRecoveryProvider(SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS,
                                                                  "assess_patient_context": assess}), sleep=no_sleep),
        evidence_retriever=BenchEvidence(), exercise_repo=BenchExerciseRepo(),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench",
    )
    outcome = asyncio.run(pipe.run(
        case_text="Adult after right knee surgery. Dizzy on standing yesterday. Walking with a frame.",
        target_language="ru", source_ids=["case_history"], presentation_contract_version="clinical_master/1",
    ))
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    result = to_generation_outcome(outcome, "ru").plan.to_api_dict()
    codes = {row["code"] for row in result.get("findings") or []}
    assert codes, "the held generation reports its findings"
    unworded = sorted(code for code in codes if finding_detail({"code": code}, "ru") is None)
    assert unworded == [], f"server findings with no catalogue sentence (served in English): {unworded}"


def test_the_read_route_words_the_servers_sentences_for_the_reader_over_a_not_ready_presentation(monkeypatch):
    """Through the real GET route: the Russian presentation is not ready, so the read carries no
    plan body (LANG-2: NOT_READY in the asked language), and the server's sentences are still in
    the reader's language - by default the language the plan was requested in, or the language
    this read asks for."""
    from copy import deepcopy

    from app.features.plan_generation.application import plan_presentations as p
    from tests.features.plan_generation.api import review_route_harness as harness

    client, factory = harness.build(monkeypatch)
    result = harness.plan()
    body = {k: deepcopy(v) for k, v in result.items() if k != "__meta"}
    body["output_language"] = "en"
    master = p.make_master(body)
    views = p.empty_presentations(master, "ru")  # ru requested, never made READY
    result["__meta"]["artifact"] = {"clinical_master": master, "plan_presentations": views}
    result["findings"] = [{"finding_id": "f-gate", "code": "CLINICAL_SAFETY_REVIEW", "message_key":
                           "finding.CLINICAL_SAFETY_REVIEW", "outcome": "PROCEED", "detail":
                           "the gate graded this case HOLD; the plan is generated for the doctor with review "
                           "state ACUTE_ACTIVATION_REVIEW"}]
    harness.add_job(factory, job_id="t3-job", result=result)
    for query, reader in (("", "ru"), ("?presentation_language=uz", "uz")):
        job = client.get(f"/api/plans/jobs/t3-job{query}").json()
        presentation = job["result"]["__meta"]["presentation"]
        assert presentation["displayed_language"] == reader  # withheld, never the English master
        assert presentation["not_ready"]["language"] == reader
        [row] = [r for r in job["result"]["findings"] if r["code"] == "CLINICAL_SAFETY_REVIEW"]
        assert (row["detail"], row["detail_language"]) == (
            _TEXT["CLINICAL_SAFETY_REVIEW"][_LANGUAGES.index(reader)], reader)
