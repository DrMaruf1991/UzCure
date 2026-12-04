"""Provider exceptions can contain full URLs; logs must retain only their type."""
import asyncio
import logging

import pytest

from app.features.plan_generation.application.ports import EvidenceQuery
from app.features.plan_generation.infrastructure.evidence_retriever import PubMedEvidenceRetriever, EvidenceUnavailable


@pytest.mark.parametrize("source", ["cache_lookup", "pubmed", "guideline"])
def test_source_exception_does_not_copy_key_or_patient_text_to_logs(monkeypatch, caplog, source):
    canary = 'SYNTHETIC_SECRET_CANARY'
    async def unavailable(*args):
        raise RuntimeError('https://example.invalid/?api_key=' + canary)
    async def empty(*args):
        return []
    retriever = PubMedEvidenceRetriever(
        cache_lookup=unavailable if source == 'cache_lookup' else empty,
        guideline_fallback=unavailable if source == 'guideline' else None,
    )
    monkeypatch.setattr(retriever, '_search_pubmed', unavailable if source in {'pubmed', 'guideline'} else empty)
    with caplog.at_level(logging.WARNING), pytest.raises(EvidenceUnavailable):
        asyncio.run(retriever.retrieve(EvidenceQuery(condition='knee rehabilitation')))
    assert canary not in caplog.text
    assert 'RuntimeError' in caplog.text
    assert f'evidence_{source}_failed' in caplog.text
