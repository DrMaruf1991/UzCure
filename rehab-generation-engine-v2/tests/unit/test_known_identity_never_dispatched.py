"""The patient's own name never reaches any provider request (register DA-3).

End to end through CandidatePipeline with a recording provider: the case names
the patient without a label, in Cyrillic and with an Uzbek case ending, while
the patient record holds the Latin spelling. All three dispatched requests are
inspected. The control run without the record name proves the test can see a
leak.
"""
import asyncio
import json

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.unit.test_authoritative_sources_survive_selective_assessment import BASE, RecordingProvider

NAMED = BASE + "\nБемор Каримов Алишер, 54 ёш. Karimovga uyda mashq qilish tavsiya etilgan."
PARTS = ("Каримов", "Алишер", "Karimov", "Alisher")


@pytest.fixture(autouse=True)
def bounded_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _run(known_identifiers):
    provider = RecordingProvider(hooks=dict(candidate_hooks.HOOKS))
    provider.requests = []
    pipeline = CandidatePipeline(
        llm=provider, evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench",
    )
    outcome = asyncio.run(pipeline.run(
        case_text=NAMED, target_language="en", source_ids=["case_history"],
        source_texts={"case_history": NAMED}, known_identifiers=known_identifiers,
    ))
    return outcome, provider.requests


def _dispatched(requests) -> str:
    return "\n".join(
        json.dumps([block["text"] for block in request.system], ensure_ascii=False) + request.user_message
        for request in requests
    )


def test_record_name_is_withheld_from_every_provider_request():
    outcome, requests = _run(("Karimov Alisher",))
    assert outcome.disposition == "PROCEED", outcome.findings
    assert len(requests) == 3
    sent = _dispatched(requests)
    for part in PARTS:
        assert part not in sent, part
    # Clinical content and demographics are still sent.
    assert "54 ёш" in sent
    assert "mashq qilish" in sent


def test_control_without_the_record_name_the_name_is_sent():
    _outcome, requests = _run(())
    sent = _dispatched(requests)
    assert "Каримов" in sent and "Karimovga" in sent
