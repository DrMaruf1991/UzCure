"""N-6: the /api/scheduler/cron/* routes are background jobs and honour SCHEDULED_LLM_JOBS_ENABLED.

Owner decision F-11 (2026-10-09): background LLM jobs are off on staging. The in-process scheduler marks
every job (MarkedScheduler), but the same paid jobs had a second trigger door: an external cron caller
with X-Cron-Secret ran them unmarked, so the gate never saw them. Each route now runs under the same
marker; with the switch false its paid call is refused before the provider or the usage ledger is
reached and the route answers {"status": "skipped"}; with the switch true the call goes through.

The routes run for real through FastAPI; behind each, the paid call is the real llm_router with a
provider double (tests/unit/test_scheduled_llm_jobs_gate.py `world`).
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.endpoints import scheduler as cron
from app.core import scheduled_llm_gate as gate
from tests.unit.test_scheduled_llm_jobs_gate import world  # noqa: F401  (fixture)

SECRET = "cron-secret-for-tests-0123456789"


async def _one_paid_call(router):
    return (await router.generate_subtask("x", system_instruction="Write the item.")).text


@pytest.fixture
def client(world, monkeypatch):  # noqa: F811
    from app.core.config import settings
    from app.services import llm_router

    monkeypatch.setattr(settings, "CRON_SECRET", SECRET)
    monkeypatch.setattr(llm_router, "get_llm_router", lambda: world.router)

    # Behind each route, the job it runs makes one paid call through the real router.
    from app.services import notification_jobs

    async def clinical_cases(mode, specialty):
        return {"created": await _one_paid_call(world.router)}

    async def journal_feed(doctor_id=None, specialty_override=None, max_results=10):
        return {"briefing": await _one_paid_call(world.router)}

    monkeypatch.setattr(notification_jobs, "doctor_clinical_case_generation_job", clinical_cases)
    monkeypatch.setattr(notification_jobs, "doctor_journal_feed_ingestion_job", journal_feed)

    from app.workers import education_news_worker

    async def briefings(db, limit, feed_id, dry_run):
        return {"rewritten": await _one_paid_call(world.router)}

    monkeypatch.setattr(education_news_worker, "backfill_journal_briefings", briefings)

    from app.services import clinical_case_translation

    async def translate(**_):
        return {"title_uz": await _one_paid_call(world.router)}

    monkeypatch.setattr(clinical_case_translation, "translate_clinical_case", translate)

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE doctor_clinical_cases (id INTEGER PRIMARY KEY, case_type VARCHAR, "
                          "title VARCHAR, title_uz VARCHAR, title_ru VARCHAR, specialty VARCHAR, difficulty VARCHAR, "
                          "content JSON, content_uz JSON, content_ru JSON, week_label VARCHAR, is_active BOOLEAN, "
                          "created_at DATETIME)"))
        conn.execute(text("INSERT INTO doctor_clinical_cases (id, case_type, title, content) "
                          "VALUES (1, 'puzzle', 'A case', '{}')"))
    from app.db import database

    monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False))

    app = FastAPI()
    app.include_router(cron.router, prefix="/api/scheduler")
    yield TestClient(app)
    engine.dispose()


PAID_ROUTES = (
    "/api/scheduler/cron/generate-clinical-cases",
    "/api/scheduler/cron/backfill-clinical-case-translations",
    "/api/scheduler/cron/backfill-journal-briefings",
    "/api/scheduler/cron/doctor-journal-feed",
)


@pytest.mark.parametrize("path", PAID_ROUTES)
def test_switch_off_the_route_sends_nothing_and_reports_skipped(client, world, monkeypatch, path):  # noqa: F811
    monkeypatch.setenv(gate.SETTING, "false")
    reply = client.post(path, headers={"X-Cron-Secret": SECRET})
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert body["status"] == "skipped" and body["job"].startswith("cron:"), body
    assert world.provider.completions.calls == 0, "the provider double was invoked"
    assert world.reserved == [], "a usage-ledger row was reserved"


@pytest.mark.parametrize("path", PAID_ROUTES)
def test_switch_on_the_route_makes_its_call(client, world, monkeypatch, path):  # noqa: F811
    monkeypatch.setenv(gate.SETTING, "true")
    reply = client.post(path, headers={"X-Cron-Secret": SECRET})
    assert reply.status_code == 200, reply.text
    assert reply.json()["status"] == "success"
    assert world.provider.completions.calls == 1
    assert gate.current_scheduled_job() is None  # the marker never outlives the request


def test_the_secret_is_still_checked_first(client, world, monkeypatch):  # noqa: F811
    monkeypatch.setenv(gate.SETTING, "false")
    assert client.post(PAID_ROUTES[0], headers={"X-Cron-Secret": "wrong"}).status_code == 403
    assert world.provider.completions.calls == 0


def test_every_cron_route_of_the_app_runs_under_the_marker():
    """Guard: a new X-Cron-Secret route cannot run a background job outside the gate."""
    from app.main import app

    def walk(routes):
        # FastAPI nests every include_router as an _IncludedRouter over the original router.
        for route in routes:
            inner = getattr(route, "original_router", None)
            if inner is not None:
                yield from walk(inner.routes)
            else:
                yield getattr(route, "path", ""), route

    cron_routes = [(path, r) for path, r in walk(app.router.routes) if "/cron/" in path]
    assert len(cron_routes) >= 5, [p for p, _ in cron_routes]
    unmarked = [p for p, r in cron_routes if not getattr(r.endpoint, "__scheduled_llm_gate__", None)]
    assert unmarked == [], unmarked
