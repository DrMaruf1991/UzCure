"""Nothing happening produces no log line, no network dial and no reload (P2-T11).

Fourteen production days logged 1,066 Redis-unavailable warnings, about 700
registry reloads, 80 empty-corpus lines and 8,519 stuck-sweep warnings, and
none of them described an event (prod-facts.md, review-backend-durability.md §2).
"""

from __future__ import annotations

import inspect
import logging
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.database import Base
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from tests.support import code_only


def test_no_redis_url_means_no_redis_dial(monkeypatch, caplog):
    import redis

    from app.services import cache_service, circuit_breaker

    dialled: list[str] = []

    def dial(url, **kwargs):
        dialled.append(url)
        raise ConnectionError("no Redis here")

    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setattr(redis, "from_url", dial)
    monkeypatch.setattr(cache_service, "_redis_client", None)
    monkeypatch.setattr(cache_service, "_redis_available", True)
    caplog.set_level(logging.INFO)
    assert circuit_breaker.get_redis_client_for_cb() is None
    assert cache_service.get_redis_client() is None
    assert dialled == [], "dialled the settings default with REDIS_URL unset"
    assert "Redis unavailable" not in caplog.text


async def test_an_empty_guideline_corpus_costs_no_embedding(monkeypatch):
    from app.services import vector_evidence_search as search

    monkeypatch.setattr(
        search, "_chunk_cache", {"vectors": np.array([]), "metadata": [], "loaded_at": time.time()}
    )
    embedded: list[str] = []

    async def embedding(text):
        embedded.append(text)
        return np.array([1.0, 0.0])

    monkeypatch.setattr(search, "_get_embedding", embedding)
    assert await search.search_guideline_chunks(object(), "knee replacement") == []
    assert embedded == [], "bought an embedding with nothing to compare it to"


def test_reloading_an_empty_corpus_logs_nothing_at_info(monkeypatch, caplog):
    from app.services import vector_evidence_search as search

    monkeypatch.setattr(search, "_chunk_cache", None)
    empty = SimpleNamespace(execute=lambda *args, **kwargs: SimpleNamespace(fetchall=lambda: []))
    caplog.set_level(logging.INFO)
    assert search._load_chunk_cache(empty) is False
    assert "No embedded chunks" not in caplog.text


class _RegistryDB:
    """A session over exercise_library: the change-marker query (`.one()`) and
    the full row load (`.all()`), counting full loads."""

    def __init__(self):
        self.marker = (1, datetime(2026, 9, 1, tzinfo=timezone.utc))
        self.rows = [_row("Knee extension")]
        self.full_loads = 0

    def query(self, *entities):
        registry = self

        class _Query:
            def filter(self, *clauses):
                return self

            def one(self):
                return registry.marker

            def all(self):
                registry.full_loads += 1
                return list(registry.rows)

        return _Query()


def _row(name: str):
    return SimpleNamespace(
        exercise_id="EX_1", to_dict=lambda: {"exercise_id": "EX_1", "canonical_name": name}
    )


@pytest.fixture
def registry(monkeypatch):
    from app.services import db_exercise_registry as reg

    for name, value in {
        "_exercise_cache": {},
        "_cache_loaded": False,
        "_cache_loaded_at": None,
        "_cache_marker": None,
        "_cache_reloaded_at": None,
        "_registry_version": 0,
    }.items():
        monkeypatch.setattr(reg, name, value)
    return reg


def test_an_unchanged_registry_is_checked_and_not_reloaded(registry, caplog):
    db = _RegistryDB()
    registry._load_cache(db)
    assert (db.full_loads, registry.get_registry_version()) == (1, 1)
    caplog.set_level(logging.INFO)
    caplog.clear()
    registry._load_cache(db)  # the TTL expired and nothing changed
    assert (db.full_loads, registry.get_registry_version()) == (1, 1)
    assert "[DBRegistry] Loaded" not in caplog.text


def test_an_edited_registry_is_reloaded_at_the_next_check(registry):
    db = _RegistryDB()
    registry._load_cache(db)
    db.marker = (1, datetime(2026, 9, 2, tzinfo=timezone.utc))
    db.rows = [_row("Knee extension, edited")]
    registry._load_cache(db)
    assert (db.full_loads, registry.get_registry_version()) == (2, 2)
    assert registry._exercise_cache["EX_1"]["canonical_name"] == "Knee extension, edited"


def test_an_edit_the_marker_cannot_see_is_still_picked_up_within_the_hour(registry, caplog):
    db = _RegistryDB()
    registry._load_cache(db)
    registry._cache_reloaded_at = time.monotonic() - 3601
    caplog.set_level(logging.INFO)
    caplog.clear()
    registry._load_cache(db)
    assert db.full_loads == 2, "the forced hourly reload bounds an edit without updated_at"
    assert registry.get_registry_version() == 1, "identical content keeps downstream caches"
    assert "[DBRegistry] Loaded" not in caplog.text


def test_an_admin_refresh_always_reloads(registry):
    db = _RegistryDB()
    registry._load_cache(db)
    registry.refresh_cache(db)
    assert (db.full_loads, registry.get_registry_version()) == (2, 2)


def test_an_idle_sweep_reports_nothing(monkeypatch):
    from app.features.plan_generation.jobs import recovery, worker
    from app.services import generation_notifications

    monkeypatch.setattr(
        recovery, "recover_orphaned_jobs", lambda db, **kwargs: SimpleNamespace(failed=[])
    )
    monkeypatch.setattr(
        recovery, "recover_stuck_approvals", lambda db: SimpleNamespace(completed=[], released=[])
    )
    monkeypatch.setattr(
        generation_notifications,
        "reconcile_completion_notices",
        lambda bind: {"recovered": 0, "deferred": 0},
    )
    swept = worker._sweep_stuck_jobs()
    assert not any(swept.values()), f"an idle sweep logs a warning every minute: {swept}"


def test_the_completion_notice_scan_looks_back_seven_days_only(monkeypatch):
    from app.services import generation_notifications as notices

    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(
        engine, tables=[PlanGenerationJob.__table__, PlanGenerationEvent.__table__]
    )
    now = datetime.now(timezone.utc)
    with sessionmaker(bind=engine)() as db:
        for job_id, age in (("recent", timedelta(days=1)), ("ancient", timedelta(days=30))):
            db.add(
                PlanGenerationJob(
                    id=job_id,
                    doctor_id=7,
                    clinic_id=11,
                    patient_id=5,
                    request_payload={},
                    request_hash=job_id,
                    status="succeeded",
                    completed_at=now - age,
                )
            )
            db.add(
                PlanGenerationEvent(
                    job_id=job_id,
                    from_state="running",
                    to_state="succeeded",
                    event_type="result_persisted",
                    meta={"notification_intent_version": 1},
                )
            )
        db.commit()
    staged: list[str] = []

    def stage(db, *, job_id, **kwargs):
        staged.append(job_id)
        return True

    monkeypatch.setattr(notices, "queue_completion_notices", stage)
    assert notices.reconcile_completion_notices(engine) == {"recovered": 1, "deferred": 0}
    assert staged == ["recent"], "the scan grew with every succeeded job ever (review §5)"
    engine.dispose()


def test_an_episode_refresh_is_logged_once():
    """A deletion: the service's own line (generation_episode.py:216-221) stays."""
    from app.features.plan_generation.infrastructure import job_repo

    assert "plan_generation_episode_refreshed" not in code_only(inspect.getsource(job_repo))
