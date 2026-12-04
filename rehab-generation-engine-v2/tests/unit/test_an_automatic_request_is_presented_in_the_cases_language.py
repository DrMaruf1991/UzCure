"""LANG-1: an automatic request is presented in the language the case is written in.

MEASURED: api/routes._resolve_output_language resolved request -> patient.primary_language ->
the fixed default PlanLanguage.from_str(None) = Uzbek Latin. A case written in Uzbek Cyrillic
for a patient with no recorded language got a Latin plan (production job 28bcc48c, cited in
the web's doctor-plans-gate.tsx:69-76).

ASSESS already states the language of every source (case_language). With neither a request
nor a patient language, the source is "case" and the requested presentation is the case
history's recognised language, decided from the first of the same three calls; no call is
added. Fixture provider only; nothing is dispatched.
"""
import asyncio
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
CASES = {
    "uz-cyrl": "Катта ёшли бемор, ўнг тизза жарроҳлигидан кейин. Юриш ҳозирча ҳассакаш билан, ҳолати барқарор.",
    "ru": "Взрослый пациент после операции на правом колене. Ходит с ходунками, состояние стабильное.",
    "uz": "Katta yoshli bemor, o'ng tizza jarrohligidan keyin. Yurish hozircha tayanch bilan, holati barqaror.",
}


class Counting:
    def __init__(self, inner):
        self.inner, self.stages = inner, []

    async def call_with_tool(self, request):
        self.stages.append(request.generation_stage)
        return await self.inner.call_with_tool(request)

    def __getattr__(self, name):
        return getattr(self.inner, name)


def _run(case_text, declared, *, provisional="en", language_from_case=True):
    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        value["source_languages"] = [{"source_id": "case_history", "language": declared}]
        return value

    provider = Counting(SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, "assess_patient_context": assess}))

    async def no_sleep(_):
        pass

    pipe = CandidatePipeline(
        llm=CandidateRecoveryProvider(provider, sleep=no_sleep),
        evidence_retriever=BenchEvidence(), exercise_repo=BenchExerciseRepo(),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench",
    )
    outcome = asyncio.run(pipe.run(
        case_text=case_text, target_language=provisional, source_ids=["case_history"],
        presentation_contract_version="clinical_master/1", language_from_case=language_from_case,
    ))
    return outcome, provider.stages


@pytest.mark.parametrize("language", ["uz-cyrl", "ru", "uz"])
def test_an_automatic_request_resolves_the_language_the_case_is_written_in(monkeypatch, language):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    outcome, stages = _run(CASES[language], language)
    assert Counter(stages) == THREE, stages
    views = outcome.artifact["plan_presentations"]
    assert (views["requested_language"], views["requested_language_source"]) == (language, "case")


@pytest.mark.parametrize("declared, case", [("mixed", "ru"), ("other", "uz"), ("en", "uz-cyrl")])
def test_a_case_language_that_is_not_recognised_keeps_the_provisional_language_and_says_so(
        monkeypatch, declared, case):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    # "en" declared over a Cyrillic text: the script contradicts it, so it is not trusted.
    outcome, stages = _run(CASES[case], declared, provisional="ru")
    assert Counter(stages) == THREE, stages
    views = outcome.artifact["plan_presentations"]
    assert (views["requested_language"], views["requested_language_source"]) == ("ru", "case_undetermined")


def test_a_requested_or_recorded_language_is_never_replaced_by_the_case(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    outcome, _ = _run(CASES["uz-cyrl"], "uz-cyrl", provisional="ru", language_from_case=False)
    views = outcome.artifact["plan_presentations"]
    assert views["requested_language"] == "ru" and "requested_language_source" not in views


def test_the_submit_resolution_names_the_case_when_no_language_is_requested_or_recorded():
    from types import SimpleNamespace

    from app.features.plan_generation.api.routes import _resolve_output_language
    from app.features.plan_generation.domain.entities import PlanLanguage

    class _Query:
        def __init__(self, patient):
            self.patient = patient

        def filter(self, *args):
            return self

        def first(self):
            return self.patient

    db = SimpleNamespace(query=lambda model: _Query(SimpleNamespace(primary_language=None)))
    # P7 (owner 2026-10-12): never an English default. The provisional language is the
    # clinician's own; without it the request is refused (OUTPUT_LANGUAGE_REQUIRED).
    import pytest
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as refused:
        _resolve_output_language(db, None, 5, 1)
    assert refused.value.detail["code"] == "OUTPUT_LANGUAGE_REQUIRED"
    automatic = _resolve_output_language(db, None, 5, 1, "ru")
    assert (automatic.language, automatic.source) == (PlanLanguage.RU, "case")
    assert _resolve_output_language(db, None, 5, 1, "uz-Cyrl").source == "case"
    assert _resolve_output_language(db, "ru", 5, 1).source == "request"
    recorded = SimpleNamespace(query=lambda model: _Query(SimpleNamespace(primary_language="uz-cyrl")))
    assert _resolve_output_language(recorded, None, 5, 1).source == "patient"
