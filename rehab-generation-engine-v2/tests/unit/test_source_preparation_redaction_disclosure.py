"""No silent transformation from withheld source material to never supplied."""
import asyncio
import json

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_runner import to_generation_outcome
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.unit.test_authoritative_sources_survive_selective_assessment import BASE, RecordingProvider


@pytest.fixture(autouse=True)
def bounded_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _run(text, sources=None):
    provider = RecordingProvider(hooks=dict(candidate_hooks.HOOKS))
    provider.requests = []
    pipeline = CandidatePipeline(
        llm=provider, evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench",
    )
    from app.features.plan_generation.domain.patient_label_ambiguity import ambiguous_label_keys

    sources = sources if sources is not None else {"case_history": text}
    # Since 3 Oct 2026 an ambiguous patient-label line is sent only after the
    # doctor accepts generating without it (patient_label_ambiguity.py); these
    # tests cover what happens after that acceptance.
    outcome = asyncio.run(pipeline.run(
        case_text=text, target_language="en", source_ids=["case_history"],
        source_texts=sources, accepted_withheld_label_lines=ambiguous_label_keys(sources),
    ))
    assert outcome.disposition == "PROCEED", outcome.findings
    return outcome, provider.requests


@pytest.mark.parametrize("source_only", [False, True])
def test_redaction_is_disclosed_to_all_three_calls_without_removed_text(source_only):
    ambiguous = "Bemor: 57 yoshli ayol. Jane Smith"
    text = BASE if source_only else BASE + "\n" + ambiguous
    outcome, requests = _run(text, {"case_history": BASE + "\n" + ambiguous})
    assert len(requests) == 3
    for request in requests:
        blocks = [block["text"] for block in request.system]
        disclosure = [block for block in blocks if "source_preparation_redactions" in block]
        assert len(disclosure) == 1
        assert "unavailable after source preparation" in disclosure[0]
        assert "not proof that the Doctor never supplied it" in disclosure[0]
        assert '"source_id": "case_history"' in disclosure[0]
        assert "Jane" not in json.dumps(blocks) + request.user_message
        assert "Smith" not in json.dumps(blocks) + request.user_message
    assert len(outcome.source_preparation_redactions) == 1
    author = json.loads(requests[1].user_message)
    verifier = json.loads(requests[2].user_message)["shared_context"]
    assert author["original_sources"] == verifier["original_sources"]
    assert "57 yoshli ayol" in author["original_sources"]["case_history"]
    assert BASE in author["original_sources"]["case_history"]


@pytest.mark.parametrize("language,fragment", [
    ("en", "privacy"), ("ru", "конфиденциальности"),
    ("uz", "maxfiylik"), ("uz-cyrl", "махфийлик"),
])
def test_informational_notice_survives_worker_and_doctor_projection(language, fragment):
    from app.features.plan_generation.api.routes import _clinical_result_view
    from app.features.plan_generation.jobs.worker import _outcome_to_result

    outcome, _ = _run(BASE + "\nBemor: 57 yoshli ayol. Jane Smith")
    generated = to_generation_outcome(outcome, language)
    result = _outcome_to_result(generated)
    result["output_language"] = language
    doctor = _clinical_result_view(result)
    notices = doctor["__meta"]["safety"]["source_preparation_notices"]
    assert len(notices) == 1
    assert fragment in notices[0]["detail"].lower()
    assert notices[0]["detail_language"] == language
    assert "Jane" not in json.dumps(doctor) and "Smith" not in json.dumps(doctor)
    assert outcome.disposition == "PROCEED"
    assert not any(row["code"] == "SOURCE_PREPARATION_REDACTION" for row in doctor["findings"])
    from app.features.plan_generation.domain.findings import reconcile_dispositions
    notice_only = {"findings": [], "__meta": {"safety": doctor["__meta"]["safety"],
        "artifact": {"requires_verification_findings_review": True}}}
    assert reconcile_dispositions(notice_only, []) == []


def test_clean_demography_and_explicit_name_do_not_claim_clinical_content_was_withheld():
    outcome, requests = _run(BASE + "\nBemor: ayol, 57 yosh.\nIsmi: Jane Smith")
    assert len(requests) == 3
    assert not any(f.get("kind") == "source_preparation_redaction" for f in outcome.findings)
    assert not outcome.source_preparation_redactions
    assert not any("source_preparation_redactions" in json.dumps(r.system) for r in requests)
    assert all("Jane" not in r.user_message for r in requests)
