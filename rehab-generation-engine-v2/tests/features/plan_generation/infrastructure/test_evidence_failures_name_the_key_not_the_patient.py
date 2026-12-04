"""A retrieval failure names the cache row, never the patient's concept.

The `evidence_cache_*` log lines were redacted to `condition_len` and
`lookup_key`. The failure path was not, and the redaction could not reach it,
because the concept travelled INSIDE the exception rather than beside it:
`_search_pubmed` raised `... for condition={query.condition!r}`, the caller
rendered that into `evidence_pubmed_failed reason=%s`, and the worker persisted
it. Nine rows on the local stack carry it in
`plan_generation_jobs.error_detail` in plaintext:

    EvidenceUnavailable: all evidence sources failed for
    condition='poststroke dysphagia aspiration' domain=safety_policy

A log can be rotated. A column is the record. So this asserts the property on
the two raises themselves, where the leak was, rather than on the log line that
was already fixed — a test on the log line is exactly the test that passed while
this was broken.

Nothing here touches the network: `PubMedService` is stubbed to return the
failure audit the retriever's own comment calls a genuine transport failure,
which is the 429 case the whole area exists for.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import pytest

from app.features.plan_generation.application.ports import EvidenceQuery
from app.features.plan_generation.infrastructure.evidence_retriever import (
    EvidenceUnavailable,
    PubMedEvidenceRetriever,
    _intervention_for,
    _source0_identity,
)
from app.services.cached_evidence_store import _make_lookup_key

# An invented case. The words are distinctive so a leak cannot hide in ordinary
# prose, and none of them describes a real patient.
CONDITION = "Empagliflozin dehydration orthostatic hypotension chronic kidney disease"
CONCEPT_WORDS = ("Empagliflozin", "dehydration", "orthostatic", "hypotension", "kidney")

QUERY = EvidenceQuery(condition=CONDITION, domain="drug_interaction", drugs=("empagliflozin",))


class _FailingAudit:
    """What PubMedService reports when the transport, not the literature, failed."""

    source = "pubmed_error"


class _FailingPubMed:
    async def search(self, *args: Any, **kwargs: Any):
        return [], _FailingAudit()


@pytest.fixture()
def _pubmed_transport_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    """Drive the REAL `_search_pubmed`, with only the vendor client stubbed.

    A stub that replaces `_search_pubmed` wholesale substitutes a synthetic
    exception whose message contains no patient text by construction — so it
    cannot observe this defect, and a test written that way stays green while
    the concept reaches the log.
    """
    import app.services.rehab.pubmed_service as pubmed_service

    monkeypatch.setattr(pubmed_service, "PubMedService", _FailingPubMed)


def _leaked(text: str) -> list[str]:
    return [word for word in CONCEPT_WORDS if word.lower() in text.lower()]


def test_the_pubmed_failure_names_the_key(_pubmed_transport_failure: None) -> None:
    retriever = PubMedEvidenceRetriever()
    with pytest.raises(EvidenceUnavailable) as raised:
        asyncio.run(retriever._search_pubmed(QUERY, _intervention_for(QUERY)))

    message = str(raised.value)
    assert not _leaked(message), f"the clinical concept is in the exception: {message}"
    # And it still identifies the row, or the redaction has cost the operator
    # the one thing the line was for.
    assert _make_lookup_key(*_source0_identity(QUERY)) in message
    assert "pubmed_error" in message


def test_the_all_sources_failure_names_the_key(
    _pubmed_transport_failure: None, caplog: pytest.LogCaptureFixture
) -> None:
    """The all-sources failure, as operators see it, names the key, not the patient.

    Since the owner's explicit-gap rule (2026-10-09) the outage is not raised to
    the job row: it is a failed retrieval plus a source gap, and the operator's
    record of it is the evidence_pubmed_failed line. That line names the key.
    (The gap's clinical subject is the doctor's disclosure, inside the encrypted
    plan result, never a log.)"""
    retriever = PubMedEvidenceRetriever()
    with caplog.at_level(logging.INFO):
        asyncio.run(retriever.retrieve(QUERY))

    [failure] = [r.getMessage() for r in caplog.records if r.getMessage().startswith("evidence_pubmed_failed")]
    assert not _leaked(failure), f"the clinical concept is in the failure line: {failure}"
    assert f"condition_len={len(CONDITION)}" in failure
    assert "domain=drug_interaction" in failure
    assert "lookup_key=" in failure


def test_no_log_line_on_the_failure_path_carries_the_concept(
    _pubmed_transport_failure: None, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The whole path, with fixture mode OFF — which is production's shape.

    `evidence_cache_demand` is allowed to carry the pair, and only where
    `validate_fixture_mode` permits it to exist at all; with the gate off, no
    line may.
    """
    import app.core.config as config

    monkeypatch.setattr(config.settings, "LLM_FIXTURE_MODE", False, raising=False)

    retriever = PubMedEvidenceRetriever()
    with caplog.at_level(logging.INFO):
        asyncio.run(retriever.retrieve(QUERY))

    leaked = _leaked(caplog.text)
    assert not leaked, f"these words reached a production log: {leaked}\n{caplog.text}"
