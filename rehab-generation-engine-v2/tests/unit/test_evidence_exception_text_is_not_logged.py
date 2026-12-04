"""Provider exceptions can contain full URLs; logs must retain only their type.

An unreadable source is the question's recorded gap (owner order 2026-10-09):
neither the log line nor the gap row the doctor's finding is built from may
carry the exception's text, its key or the patient's words.
"""
import asyncio
import json
import logging

import pytest

from app.features.plan_generation.application.evidence_gaps import SOURCE_GAP_AUDIT
from app.features.plan_generation.application.ports import EvidenceQuery
from app.features.plan_generation.infrastructure.evidence_retriever import PubMedEvidenceRetriever

PATIENT_TEXT = 'SYNTHETIC_PATIENT_CONDITION_CANARY'


@pytest.mark.parametrize("source", ["cache_lookup", "pubmed"])
def test_source_exception_does_not_copy_key_or_patient_text_to_logs(monkeypatch, caplog, source):
    canary = 'SYNTHETIC_SECRET_CANARY'
    async def unavailable(*args):
        raise RuntimeError('https://example.invalid/?api_key=' + canary)
    async def empty(*args):
        return []
    retriever = PubMedEvidenceRetriever(cache_lookup=unavailable if source == 'cache_lookup' else empty)
    monkeypatch.setattr(retriever, '_search_pubmed', unavailable if source == 'pubmed' else empty)
    # An unreadable cache is a recorded miss (C5-3); the empty source answers.
    # An unreadable source is the question's gap; neither raises.
    with caplog.at_level(logging.WARNING):
        found = asyncio.run(retriever.retrieve(
            EvidenceQuery(condition='knee rehabilitation ' + PATIENT_TEXT, query_id='q1')))
    assert found == []
    assert canary not in caplog.text and PATIENT_TEXT not in caplog.text
    assert 'RuntimeError' in caplog.text
    assert f'evidence_{source}_failed' in caplog.text
    gap_rows = [row for row in retriever.query_audit if row.get('kind') == SOURCE_GAP_AUDIT]
    assert len(gap_rows) == (1 if source == 'pubmed' else 0)
    # The gap row names codes, the question id and the case's own item words;
    # never the provider's exception text or its key.
    assert canary not in json.dumps(gap_rows) and 'api_key' not in json.dumps(gap_rows)
