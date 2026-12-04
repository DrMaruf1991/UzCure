"""Four live episode observers must not consume the Doctor's mutation budget.

The staging reproduction used four Chrome sessions polling every two seconds:
all four received 429 at 09:15:49Z on 2026-10-01. This compresses those 120 polls
into one real PostgreSQL counter window; no counter or identity function is mocked.
"""

import asyncio
import uuid

import httpx
import jwt
import pytest
from fastapi import FastAPI, HTTPException
from sqlalchemy import create_engine, text

from app.core import rate_middleware as rm
from app.core.rate_limit_pg import PostgresBackedLimiter, PostgresRateLimitStorage
from app.core.security import settings

# F-07: every PostgreSQL test reads ONE variable, TEST_DATABASE_URL (the gate exports it).
# This module builds its own table, so it runs in the conftest's per-module scratch database
# on that server (pg_scratch_database), never in the shared migrated test database.
pytestmark = [pytest.mark.integration]


@pytest.fixture(scope="module")
def dsn(pg_scratch_database):
    return pg_scratch_database


@pytest.fixture
def app(monkeypatch, dsn):
    assert "test" in dsn.rsplit("/", 1)[-1] and "staging" not in dsn
    engine = create_engine(dsn)
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS rate_limit_counters (key TEXT PRIMARY KEY, count BIGINT NOT NULL DEFAULT 0, expires_at TIMESTAMPTZ NOT NULL)"
            )
        )
    storage = PostgresRateLimitStorage(dsn)
    limiter = PostgresBackedLimiter(storage)
    monkeypatch.setattr(rm, "_rate_limit_disabled_for_tests", lambda: False)
    monkeypatch.setattr(rm._manager, "get_limiter", lambda: (limiter, "postgres"))
    monkeypatch.delenv("PLAN_STATUS_REQUESTS_PER_MINUTE", raising=False)
    app = FastAPI()
    app.add_middleware(rm.RateLimitMiddleware, requests_per_minute=100)

    @app.get("/api/plans/jobs/{job_id}")
    def status(job_id: str):
        if job_id == "00000000000000000000000000000000":
            raise HTTPException(403, "outside Doctor's scope")
        return {"job_id": job_id, "status": "running"}

    @app.post("/api/plans/jobs/{job_id}")
    @app.post("/api/plans/jobs")
    def mutation(job_id: str = ""):
        return {"accepted": True}

    @app.get("/api/plans/jobs/{job_id}/original")
    @app.get("/api/patients")
    def ordinary(job_id: str = ""):
        return {"ok": True}

    yield app
    # Dedicated disposable DB, never a clinical target. Do not reset shared live counters.
    engine.dispose()


def auth(subject=None):
    return {
        "Authorization": "Bearer "
        + jwt.encode(
            {"sub": subject or str(uuid.uuid4()), "exp": 4102444800},
            settings.SECRET_KEY,
            algorithm=settings.ALGORITHM,
        )
    }


@pytest.mark.asyncio
async def test_four_two_second_poll_streams_and_ordinary_work_fit_one_window(app):
    headers = auth()
    paths = ["/api/plans/jobs/" + uuid.uuid4().hex for _ in range(4)]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        responses = []
        for tick in range(30):
            responses.extend(await asyncio.gather(*(client.get(p, headers=headers) for p in paths)))
            if tick % 3 == 0:
                responses.extend(
                    await asyncio.gather(
                        client.get("/api/patients", headers=headers),
                        client.post("/api/plans/jobs", headers=headers),
                    )
                )
    assert len(responses) == 140
    assert all(r.status_code == 200 for r in responses), {
        code: sum(r.status_code == code for r in responses)
        for code in {r.status_code for r in responses}
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/api/patients"),
        ("POST", "/api/plans/jobs"),
        ("POST", "/api/plans/jobs/" + uuid.uuid4().hex),
        ("GET", "/api/plans/jobs/not-a-uuid"),
        ("GET", "/api/plans/jobs/" + uuid.uuid4().hex + "/original"),
    ],
    ids=["patient-list", "create-plan", "mutate-job", "invalid-job-id", "original-plan"],
)
async def test_mutations_and_unrecognized_status_paths_keep_existing_budget(app, method, path):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = auth()
        responses = [await client.request(method, path, headers=headers) for _ in range(101)]
    assert all(r.status_code == 200 for r in responses[:100])
    assert responses[-1].status_code == 429


@pytest.mark.asyncio
async def test_two_worker_apps_share_one_finite_poll_budget(app):
    other = FastAPI()
    other.router.routes = app.router.routes
    other.add_middleware(rm.RateLimitMiddleware, requests_per_minute=100)
    headers = auth()
    async with (
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as first,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=other), base_url="http://test"
        ) as second,
    ):
        for _ in range(90):
            results = await asyncio.gather(
                *(
                    c.get("/api/plans/jobs/" + uuid.uuid4().hex, headers=headers)
                    for c in (first, second)
                )
            )
            assert all(r.status_code == 200 for r in results)
        assert (
            await second.get("/api/plans/jobs/" + uuid.uuid4().hex, headers=headers)
        ).status_code == 429


@pytest.mark.asyncio
async def test_signed_cookie_status_reads_still_reach_endpoint_authorization(app):
    token = auth()["Authorization"][7:]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        cookies={settings.COOKIE_NAME_ACCESS: token},
    ) as client:
        responses = [await client.get("/api/plans/jobs/" + uuid.uuid4().hex) for _ in range(120)]
        assert all(r.status_code == 200 for r in responses)
        denied = await client.get("/api/plans/jobs/00000000000000000000000000000000")
        assert denied.status_code == 403


@pytest.mark.asyncio
async def test_poll_traffic_remains_under_shared_burst_protection(app):
    app.add_middleware(rm.BurstProtectionMiddleware, requests_per_second=2)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = auth()
        responses = await asyncio.gather(
            *(client.get("/api/plans/jobs/" + uuid.uuid4().hex, headers=headers) for _ in range(3))
        )
        assert sorted(r.status_code for r in responses) == [200, 200, 429]
        # Burst block applies to ordinary work too; the new traffic class is not a bypass.
        assert (await client.get("/api/patients", headers=headers)).status_code == 429


@pytest.mark.parametrize("value", ["0", "-1", "unbounded", "1.5"])
def test_invalid_poll_budget_cannot_disable_protection(app, monkeypatch, value):
    monkeypatch.setenv("PLAN_STATUS_REQUESTS_PER_MINUTE", value)
    with pytest.raises(ValueError):
        rm.RateLimitMiddleware(app)


@pytest.mark.asyncio
async def test_configured_lower_status_budget_is_enforced(app, monkeypatch):
    monkeypatch.setenv("PLAN_STATUS_REQUESTS_PER_MINUTE", "2")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = auth()
        path = "/api/plans/jobs/" + str(uuid.uuid4())
        responses = [await client.get(path, headers=headers) for _ in range(3)]
        assert [r.status_code for r in responses] == [200, 200, 429]
    assert responses[-1].headers["retry-after"] == "60"


@pytest.mark.asyncio
async def test_poll_bucket_is_finite_and_different_doctor_keeps_own_capacity(app):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = auth()
        path = "/api/plans/jobs/" + uuid.uuid4().hex
        responses = [await client.get(path, headers=headers) for _ in range(181)]
        assert all(r.status_code == 200 for r in responses[:180])
        assert responses[-1].status_code == 429
        assert responses[-1].headers["retry-after"] == "60"
        assert (await client.get(path, headers=auth())).status_code == 200
        assert (await client.post("/api/plans/jobs", headers=headers)).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("credential", [None, "forged", "expired"])
async def test_unauthenticated_or_invalid_tokens_never_gain_poll_budget(app, credential):
    headers = {}
    if credential == "forged":
        headers = {"Authorization": "Bearer forged"}
    if credential == "expired":
        headers = {
            "Authorization": "Bearer "
            + jwt.encode({"sub": "1", "exp": 1}, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
        }
    # A distinct client IP per parameter avoids accidental interaction between tests.
    transport = httpx.ASGITransport(app=app, client=(str(uuid.uuid4()), 1234))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        responses = [
            await client.get("/api/plans/jobs/" + uuid.uuid4().hex, headers=headers)
            for _ in range(101)
        ]
    assert all(r.status_code == 200 for r in responses[:100])
    assert responses[-1].status_code == 429
