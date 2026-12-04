"""W8 minimum-necessary: a labelled date of birth or home address never reaches a provider.

The fact taxonomy (domain/fact_categories.py) files "address" and "exact date of birth"
under `identifier`, which is "never forwarded". The privacy boundary that runs before the
first model call (app/core/phi_deid.deidentify, called by CandidatePipeline.prepare_source)
redacted labelled names and labelled record numbers, but a labelled birth date passed
because generation keeps calendar dates for the clinical timeline (keep_dates=True), and a
labelled home address had no rule at all. Both reached all three provider requests.

End to end through CandidatePipeline with a recording provider, in the four languages the
product accepts. The clinical timeline date and the age remain in the requests.
"""
import asyncio
import json

import pytest

from app.core.phi_deid import deidentify
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.unit.test_authoritative_sources_survive_selective_assessment import BASE, RecordingProvider

# (label line, private values that must not be dispatched)
LINES = {
    "en_dob": ("Date of birth: 14.03.1958", ("14.03.1958",)),
    "en_dob_short": ("DOB - 1958-03-14", ("1958-03-14",)),
    "ru_dob": ("Дата рождения: 14.03.1958", ("14.03.1958",)),
    "ru_dob_short": ("Д.р.: 14 марта 1958", ("14 марта 1958",)),
    "uz_dob": ("Tug'ilgan sana: 14.03.1958", ("14.03.1958",)),
    "uzc_dob": ("Туғилган санаси: 14.03.1958", ("14.03.1958",)),
    "en_addr": ("Address: 12 Navoi street, apt 5, Tashkent", ("Navoi street", "apt 5")),
    "en_home": ("Home address - 7 Amir Temur ave", ("Amir Temur",)),
    "ru_addr": ("Адрес: г. Ташкент, ул. Навои, д. 12, кв. 5", ("ул. Навои", "кв. 5")),
    "ru_reg": ("Адрес проживания: Чиланзар 9, дом 14", ("Чиланзар 9",)),
    "uz_addr": ("Manzil: Toshkent sh., Navoiy ko'chasi 12", ("Navoiy ko'chasi",)),
    "uzc_addr": ("Манзили: Тошкент ш., Навоий кўчаси 12", ("Навоий кўчаси",)),
}
TIMELINE = "Right total knee arthroplasty on 03.08.2026."


@pytest.fixture(autouse=True)
def bounded_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


@pytest.mark.parametrize("key", sorted(LINES))
def test_boundary_withholds_labelled_birth_date_and_address(key):
    line, private = LINES[key]
    prepared = deidentify(BASE + "\n" + line + "\n" + TIMELINE, keep_dates=True)
    for value in private:
        assert value not in prepared, (key, prepared)
    assert "03.08.2026" in prepared  # the clinical timeline is kept
    assert "68-year-old" in prepared  # the age is kept


@pytest.mark.parametrize(
    "text",
    [
        "Surgery date: 03.08.2026",  # a clinical date with a label is not a birth date
        "Admission: 01.09.2026; discharge: 05.09.2026",
        "Lives alone on the 3rd floor without a lift.",  # home situation is clinical
        "Живёт одна на 3 этаже без лифта.",
        "Uyda yolg'iz yashaydi.",
        "Target: walk to the address of the clinic unaided.",
    ],
)
def test_clinical_dates_and_home_situation_are_unchanged(text):
    assert deidentify(text, keep_dates=True) == text


def _dispatched(text):
    provider = RecordingProvider(hooks=dict(candidate_hooks.HOOKS))
    provider.requests = []
    pipeline = CandidatePipeline(
        llm=provider, evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench",
    )
    asyncio.run(pipeline.run(
        case_text=text, target_language="en", source_ids=["case_history"],
        source_texts={"case_history": text}, known_identifiers=(),
    ))
    assert provider.requests, "the pipeline dispatched nothing; the test cannot see a leak"
    return "\n".join(
        json.dumps([block["text"] for block in request.system], ensure_ascii=False) + request.user_message
        for request in provider.requests
    )


@pytest.mark.parametrize("key", ["en_dob", "ru_dob", "uz_dob"])
def test_no_provider_request_carries_a_labelled_birth_date_or_address(key):
    line, private = LINES[key]
    sent = _dispatched(BASE + "\n" + line + "\n" + TIMELINE)
    for value in private:
        assert value not in sent, (key, value)
    assert "03.08.2026" in sent


def test_exact_dob_redaction_preserves_adjacent_age_and_function():
    redactions = []
    result = deidentify("Date of birth: 1958-03-14 age 68, cannot walk unaided.", keep_dates=True, redactions=redactions)
    assert "1958-03-14" not in result
    assert "age 68, cannot walk unaided." in result
    assert not any(r["clinical_content_may_have_been_withheld"] for r in redactions)


@pytest.mark.parametrize("label", ["Address", "Адрес", "Manzil", "Манзили"])
def test_unstructured_address_never_silently_removes_clinical_facts(label):
    text = label + ": 12 Example Street. Lives alone on the third floor without a lift. Severe dyspnea at rest."
    redactions = []
    prepared = deidentify(text, keep_dates=True, redactions=redactions)
    assert "Example Street" not in prepared
    assert {"reason": "source_preparation_failed", "clinical_content_may_have_been_withheld": True} in redactions
    provider = RecordingProvider(hooks=dict(candidate_hooks.HOOKS))
    provider.requests = []
    pipeline = CandidatePipeline(llm=provider, evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench")
    outcome = asyncio.run(pipeline.run(case_text=BASE + "\n" + text, target_language="en",
        source_ids=["case_history"], source_texts={"case_history": BASE + "\n" + text}, known_identifiers=()))
    assert provider.requests == []
    assert outcome.disposition != "completed"
    assert any(r["clinical_content_may_have_been_withheld"] for r in outcome.source_preparation_redactions)


def test_long_address_does_not_leak_after_old_160_character_limit():
    private = "Example Street " * 20
    redactions = []
    result = deidentify("Address: " + private + "; Clinical section retained.", keep_dates=True, redactions=redactions)
    assert "Example Street" not in result
    assert "Clinical section retained." in result
    assert redactions[-1]["clinical_content_may_have_been_withheld"]
