"""A weekly evidence ingest that caches no article is a failed run, not an executed one.

`bulk_ingest_common_conditions` counted a condition whose search succeeded with
zero articles as a success, and the scheduler job read `articles_cached` /
`errors` keys the stats never carried, so every run logged "0 articles cached,
0 errors" and the run ledger recorded "executed" while the cache stayed empty.
The stats now carry the counts the scheduler reads, a 0-article run is marked
failed with an ERROR log, and the job raises so the ledger records the error.
"""

from __future__ import annotations

import asyncio
import logging

import pytest

from app.services import background_scheduler, cached_evidence_store


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _ingest_returning(results_per_condition):
    async def _ingest(db, condition, intervention="rehabilitation", **kwargs):
        return {
            "condition": condition,
            "intervention": intervention,
            "lookup_key": f"{condition}|{intervention}",
            "results": results_per_condition(condition),
            "level": "C",
            "confidence": "Limited",
        }

    return _ingest


def test_a_run_that_caches_nothing_is_recorded_as_failed(monkeypatch, caplog):
    # Unit-only admission seam: preserve dormant aggregation behavior, not
    # evidence of a real supported service principal or reviewed rights.
    monkeypatch.setattr("app.features.plan_generation.infrastructure.retrieval_permissions.require_background_source_authority", lambda: None)
    monkeypatch.setattr(
        cached_evidence_store, "ingest_from_pubmed", _ingest_returning(lambda _c: 0)
    )
    with caplog.at_level(logging.WARNING, logger="app.services.cached_evidence_store"):
        stats = _run(cached_evidence_store.bulk_ingest_common_conditions(object()))
    assert stats["articles_cached"] == 0
    assert stats["status"] == "failed"
    assert stats["errors"] == stats["total"] == stats["empty"]
    assert stats["success"] == 0
    assert any(
        record.levelno == logging.ERROR and "NO articles" in record.getMessage()
        for record in caplog.records
    ), [record.getMessage() for record in caplog.records]


def test_a_run_that_caches_something_counts_the_articles_and_the_empty_conditions(monkeypatch):
    # Unit-only admission seam: preserve dormant aggregation behavior, not
    # evidence of a real supported service principal or reviewed rights.
    monkeypatch.setattr("app.features.plan_generation.infrastructure.retrieval_permissions.require_background_source_authority", lambda: None)
    monkeypatch.setattr(
        cached_evidence_store,
        "ingest_from_pubmed",
        _ingest_returning(lambda condition: 3 if condition == "stroke" else 0),
    )
    stats = _run(cached_evidence_store.bulk_ingest_common_conditions(object()))
    # "stroke" appears twice in CONDITIONS (two interventions).
    assert stats["articles_cached"] == 6
    assert stats["success"] == 2
    assert stats["empty"] == stats["total"] - 2
    assert stats["errors"] == stats["empty"]
    assert stats["status"] == "partial"


class _Session:
    def close(self):
        pass


@pytest.mark.parametrize("cached", [0, None])
def test_the_scheduler_job_raises_when_no_article_was_cached(monkeypatch, cached):
    """An exception is what the APScheduler listener records as an error."""

    async def _bulk(db):
        return {"total": 30, "articles_cached": cached, "errors": 30, "status": "failed"}

    monkeypatch.setattr(background_scheduler, "SessionLocal", _Session)
    monkeypatch.setattr(cached_evidence_store, "bulk_ingest_common_conditions", _bulk)
    with pytest.raises(RuntimeError, match="cached no articles"):
        _run(background_scheduler.evidence_cache_ingest_job())


def test_the_scheduler_job_raises_when_the_ingest_itself_blows_up(monkeypatch):
    async def _bulk(db):
        raise ConnectionError("pubmed unreachable")

    monkeypatch.setattr(background_scheduler, "SessionLocal", _Session)
    monkeypatch.setattr(cached_evidence_store, "bulk_ingest_common_conditions", _bulk)
    with pytest.raises(RuntimeError, match="cached no articles"):
        _run(background_scheduler.evidence_cache_ingest_job())


def test_the_scheduler_job_completes_when_articles_were_cached(monkeypatch):
    async def _bulk(db):
        return {"total": 30, "articles_cached": 41, "errors": 2, "status": "partial"}

    monkeypatch.setattr(background_scheduler, "SessionLocal", _Session)
    monkeypatch.setattr(cached_evidence_store, "bulk_ingest_common_conditions", _bulk)
    assert _run(background_scheduler.evidence_cache_ingest_job()) is None


@pytest.mark.parametrize("synthetic_result", [0, 3])
def test_unsupported_service_authority_cannot_report_empty_or_successful_ingestion(monkeypatch, synthetic_result):
    calls = []
    async def ingest(*args, **kwargs):
        calls.append("source")
        return {"results": synthetic_result}
    monkeypatch.setattr(cached_evidence_store, "ingest_from_pubmed", ingest)
    stats = _run(cached_evidence_store.bulk_ingest_common_conditions(object()))
    assert calls == [], "Bulk entry must refuse unsupported service authority before dispatch"
    assert stats["articles_cached"] == stats["conditions_processed"] == stats["success"] == 0
    assert stats["status"] == "blocked_permission"
    assert stats["code"] == "SOURCE_PERMISSION_REQUIRED" and stats["errors"] == 1


def test_actual_blocked_ingestion_is_not_recorded_as_scheduler_success(monkeypatch):
    monkeypatch.setattr(background_scheduler, "SessionLocal", _Session)
    with pytest.raises(RuntimeError, match="cached no articles"):
        _run(background_scheduler.evidence_cache_ingest_job())
