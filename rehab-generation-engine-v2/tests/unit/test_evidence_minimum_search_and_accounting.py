"""Search index terms first, count actual NCBI attempts, retain complete audit."""

import asyncio
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidateOutcome
from app.features.plan_generation.application.candidate_runner import candidate_safety_meta
from app.features.plan_generation.application.ports import EvidenceQuery
from app.features.plan_generation.infrastructure.evidence_retriever import PubMedEvidenceRetriever
from app.services.rehab import pubmed_service as pubmed


@pytest.mark.asyncio
async def test_assessor_index_terms_are_first_and_stop_when_evidence_is_found(monkeypatch):
    seen = []
    query = EvidenceQuery(
        condition="traumatic central cord syndrome",
        intervention="rehabilitation",
        population="adults with incomplete cervical spinal cord injury after decompression and fusion",
        rehabilitation_phase="outpatient rehabilitation",
        search_condition="central cord syndrome",
        search_intervention="rehabilitation",
        query_id="q1",
        domain="exercise",
    )

    async def search(self, condition, intervention, **kwargs):
        seen.append((condition, intervention))
        row = SimpleNamespace(
            pmid="12345678",
            title="Central cord syndrome rehabilitation",
            abstract="Traumatic central cord syndrome rehabilitation in adults.",
            journal="Synthetic",
            year="2026",
            url="https://example.invalid/article",
        )
        return [row], pubmed.SearchAuditRecord(
            condition, intervention, "synthetic", source="pubmed_live"
        )

    monkeypatch.setattr(pubmed.PubMedService, "search", search)
    result = await PubMedEvidenceRetriever().retrieve(query)
    assert result and seen == [("central cord syndrome", "(rehabilitation)")]


@pytest.mark.asyncio
@pytest.mark.usefixtures("reviewed_pubmed_transport")
async def test_dispatch_records_every_ncbi_subrequest_and_retry_without_secrets(monkeypatch):
    class Limiter:
        async def acquire_async(self, max_wait=None):
            pass

        async def defer_async(self, delay):
            pass

    monkeypatch.setattr(
        "app.services.rehab.ncbi_rate_limiter.get_ncbi_rate_limiter", lambda: Limiter()
    )
    monkeypatch.setattr(pubmed, "_NCBI_RETRY_BASE_DELAY", 0)

    class Client:
        def __init__(self):
            self.count = 0

        async def get(self, url, params):
            self.count += 1
            return SimpleNamespace(status_code=429 if self.count == 1 else 200, headers={})

    class Service:
        async def search(self, *args, **kwargs):
            client = Client()
            for endpoint in ("esearch", "esummary", "efetch"):
                await pubmed._aget_with_retry(
                    client,
                    pubmed.PUBMED_API + "/" + endpoint + ".fcgi",
                    params={"api_key": "must-not-record", "term": "clinical query text"},
                )
            return [], SimpleNamespace(source="pubmed_live_empty")

    retriever = PubMedEvidenceRetriever()
    await retriever._shared_pubmed_search(Service(), "condition", "intervention")
    row = next(row for row in retriever.query_audit if row["kind"] == "pubmed_dispatch")
    requests = row.get("http_requests", [])
    assert len(requests) == 4, row
    assert [r["http_status"] for r in requests] == [429, 200, 200, 200]
    assert "must-not-record" not in str(requests) and "clinical query text" not in str(requests)


def test_complete_operator_audit_survives_metadata_projection():
    outcome = CandidateOutcome(disposition="PROCEED", artifact={})
    outcome.evidence_query_audit = [{"kind": "probe", "ordinal": i} for i in range(75)]
    metadata = candidate_safety_meta(outcome)
    assert metadata["evidence_query_audit"] == outcome.evidence_query_audit


def test_http_metadata_deduplicates_attempt_ids_and_marks_legacy_unknown():
    outcome = CandidateOutcome(disposition="PROCEED", artifact={})
    attempts = [
        dict(request_id="one", attempt=1, http_status=429),
        dict(request_id="two", attempt=2, http_status=200),
    ]
    outcome.evidence_query_audit = [
        dict(kind="pubmed_dispatch", http_requests=attempts),
        dict(kind="pubmed_dispatch", http_requests=attempts),
    ]
    meta = candidate_safety_meta(outcome)
    assert (
        meta["evidence_ncbi_http_requests"],
        meta["evidence_ncbi_http_retries"],
        meta["evidence_ncbi_http_429s"],
    ) == (2, 1, 1)
    assert meta["evidence_ncbi_http_accounting_complete"]
    outcome.evidence_query_audit.append(dict(kind="pubmed_dispatch", physical_request=True))
    assert not candidate_safety_meta(outcome)["evidence_ncbi_http_accounting_complete"]


@pytest.mark.asyncio
@pytest.mark.usefixtures("reviewed_pubmed_transport")
async def test_parallel_searches_keep_http_attempts_in_their_own_capture(monkeypatch):
    class Limiter:
        async def acquire_async(self, max_wait=None):
            await asyncio.sleep(0)

    monkeypatch.setattr(
        "app.services.rehab.ncbi_rate_limiter.get_ncbi_rate_limiter", lambda: Limiter()
    )

    class Client:
        async def get(self, url, params):
            await asyncio.sleep(0)
            return SimpleNamespace(status_code=200, headers={})

    async def run(endpoint):
        with pubmed.capture_ncbi_requests() as rows:
            await pubmed._aget_with_retry(
                Client(), pubmed.PUBMED_API + "/" + endpoint + ".fcgi", params={}
            )
        return rows

    first, second = await asyncio.gather(run("esearch"), run("efetch"))
    assert [row["endpoint"] for row in first] == ["esearch.fcgi"]
    assert [row["endpoint"] for row in second] == ["efetch.fcgi"]
    assert first[0]["request_id"] != second[0]["request_id"]


@pytest.mark.asyncio
@pytest.mark.usefixtures("reviewed_pubmed_transport")
async def test_transport_failure_and_cancelled_http_attempts_remain_recorded(monkeypatch):
    import httpx

    class Limiter:
        async def acquire_async(self, max_wait=None):
            pass

    monkeypatch.setattr(
        "app.services.rehab.ncbi_rate_limiter.get_ncbi_rate_limiter", lambda: Limiter()
    )
    monkeypatch.setattr(pubmed, "_NCBI_RETRY_BASE_DELAY", 0)

    class FailingClient:
        async def get(self, url, params):
            raise httpx.ReadTimeout("must-not-record")

    with pubmed.capture_ncbi_requests() as rows:
        with pytest.raises(httpx.ReadTimeout):
            await pubmed._aget_with_retry(
                FailingClient(), pubmed.PUBMED_API + "/esearch.fcgi", params={}
            )
    assert len(rows) == 3 and all(row["outcome"] == "failed" for row in rows)
    assert "must-not-record" not in str(rows)

    class CancelledClient:
        async def get(self, url, params):
            raise asyncio.CancelledError()

    with pubmed.capture_ncbi_requests() as cancelled:
        with pytest.raises(asyncio.CancelledError):
            await pubmed._aget_with_retry(
                CancelledClient(), pubmed.PUBMED_API + "/efetch.fcgi", params={}
            )
    assert len(cancelled) == 1 and cancelled[0]["outcome"] == "cancelled"


def test_index_forms_preserve_drugs_and_do_not_mutate_original_question():
    from dataclasses import asdict

    from app.features.plan_generation.infrastructure.evidence_retriever import _pubmed_query_forms

    query = EvidenceQuery(
        condition="novel clinical condition",
        intervention="balance training",
        population="specific cohort",
        rehabilitation_phase="late phase",
        search_condition="clinical condition",
        search_intervention="balance training",
        drugs=("example-drug",),
        query_id="q",
        domain="exercise",
    )
    before = asdict(query)
    forms = _pubmed_query_forms(query)
    # The drug-carrying forms come first; drug-free forms (EV-3) follow only
    # as a labelled relaxation when those find nothing.
    with_drug = [f for f in forms if not f[2].endswith("drug_qualifier_dropped") and f[2] != "intervention_dropped"]
    relaxed = [f for f in forms if f[2].endswith("drug_qualifier_dropped")]
    # The last rung drops the intervention WORDING but keeps the drugs: a drug
    # question is the drug (staging 99b33e08, 2026-10-16).
    last = [f for f in forms if f[2] == "intervention_dropped"]
    assert len(with_drug) == 2 and forms[:2] == with_drug and forms[0][0] == "clinical condition"
    assert all("example-drug" in intervention for _, intervention, _ in with_drug)
    assert relaxed and all("example-drug" not in intervention for _, intervention, _ in relaxed)
    assert last and forms[-len(last):] == last
    assert all("example-drug" in intervention and "balance training" not in intervention for _, intervention, _ in last)
    assert all("balance training" in intervention for _, intervention, _ in with_drug + relaxed)
    assert all(
        "specific cohort" not in intervention and "late phase" not in intervention
        for _, intervention, _ in forms
    )
    assert asdict(query) == before

from tests.unit.retrieval_permission_fixture import retrieval_authority_store, reviewed_pubmed_transport  # noqa: F401,E402
