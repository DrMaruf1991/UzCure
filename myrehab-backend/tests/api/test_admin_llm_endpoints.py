"""Admin LLM provider endpoint tests.

Covers CRUD over `llm_provider_configs` plus the live model-catalogue
proxy. Uses a mounted mini-app + dep overrides + fake Session so the
test does not require Postgres or real upstream API calls.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user
from app.api.endpoints.admin_llm import router as admin_llm_router
from app.db.database import get_db


# ──────────────────────────────────────────────────────────────────────────
# Fake DB session
# ──────────────────────────────────────────────────────────────────────────


class _FakeQuery:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *a, **kw):
        return self

    def order_by(self, *a, **kw):
        return self

    def all(self):
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None


class _FakeSession:
    def __init__(self, rows=None):
        self.rows = rows or []
        self.added = []
        self.deleted = []
        self.committed = False

    def query(self, *a, **kw):
        return _FakeQuery(self.rows)

    def add(self, obj):
        self.added.append(obj)

    def delete(self, obj):
        self.deleted.append(obj)
        self.rows = [r for r in self.rows if r is not obj]

    def commit(self):
        self.committed = True

    def refresh(self, obj):
        # Stamp timestamps so the response serialiser doesn't crash on None.
        now = datetime.now(timezone.utc)
        if not getattr(obj, "created_at", None):
            obj.created_at = now
        obj.updated_at = now


def _make_row(name, *, model="claude-opus-4-7", priority=10, enabled=True, key="abc"):
    now = datetime.now(timezone.utc)
    return SimpleNamespace(
        name=name,
        display_name=name.title(),
        default_model=model,
        api_key_encrypted=key,
        base_url=None,
        is_enabled=enabled,
        priority=priority,
        extra_config=None,
        created_at=now,
        updated_at=now,
    )


# ──────────────────────────────────────────────────────────────────────────
# App / client fixtures
# ──────────────────────────────────────────────────────────────────────────


def _make_client(session: _FakeSession) -> TestClient:
    app = FastAPI()
    app.include_router(admin_llm_router, prefix="/api/admin/llm/providers")
    app.dependency_overrides[get_db] = lambda: session
    # `require_admin()` returns a fresh inner function each call, so the
    # only stable hook is `get_current_user` — override it with a stub
    # admin user the factory's `if role == "admin"` check accepts.
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1, role="admin")
    return TestClient(app, raise_server_exceptions=True)


@pytest.fixture(autouse=True)
def _no_cache_invalidate(monkeypatch):
    # Avoid touching the real factory cache module on every test.
    from app.features.plan_generation.infrastructure import llm_factory

    monkeypatch.setattr(llm_factory, "invalidate_cache", lambda: None)


# ──────────────────────────────────────────────────────────────────────────
# CRUD
# ──────────────────────────────────────────────────────────────────────────


def test_list_providers_empty():
    client = _make_client(_FakeSession([]))
    resp = client.get("/api/admin/llm/providers")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"providers": []}


def test_list_providers_returns_rows():
    rows = [
        _make_row("anthropic", priority=1),
        _make_row("openai", model="gpt-5", priority=2),
    ]
    client = _make_client(_FakeSession(rows))
    resp = client.get("/api/admin/llm/providers")
    assert resp.status_code == 200, resp.text
    body = resp.json()["providers"]
    assert [p["name"] for p in body] == ["anthropic", "openai"]
    assert body[0]["has_api_key"] is True
    assert body[1]["default_model"] == "gpt-5"


def test_upsert_creates_new_when_missing():
    session = _FakeSession([])  # no existing row
    client = _make_client(session)
    resp = client.put(
        "/api/admin/llm/providers/anthropic",
        json={
            "display_name": "Anthropic",
            "default_model": "claude-opus-4-7",
            "api_key": "sk-test",
            "priority": 1,
            "is_enabled": True,
        },
    )
    assert resp.status_code == 200, resp.text
    assert session.committed
    # upsert_provider now also writes a security audit row (P0-4), so
    # session.added holds the provider config (first) plus one AuditLog.
    from app.models.audit_log import AuditLog

    assert sum(isinstance(x, AuditLog) for x in session.added) == 1
    non_audit = [x for x in session.added if not isinstance(x, AuditLog)]
    assert len(non_audit) == 1
    added = non_audit[0]
    assert added.name == "anthropic"
    assert added.default_model == "claude-opus-4-7"
    assert added.api_key_encrypted == "sk-test"


def test_upsert_create_requires_api_key():
    client = _make_client(_FakeSession([]))
    resp = client.put(
        "/api/admin/llm/providers/anthropic",
        json={
            "display_name": "Anthropic",
            "default_model": "claude-opus-4-7",
            "priority": 1,
        },
    )
    assert resp.status_code == 400
    assert "api_key required" in resp.json()["detail"]


def test_upsert_updates_existing_keeps_key_when_omitted():
    existing = _make_row("openai", model="gpt-4.1", priority=2, key="old-key")
    session = _FakeSession([existing])
    client = _make_client(session)
    resp = client.put(
        "/api/admin/llm/providers/openai",
        json={
            "display_name": "OpenAI",
            "default_model": "gpt-5",
            "priority": 3,
            "is_enabled": True,
        },
    )
    assert resp.status_code == 200, resp.text
    assert existing.default_model == "gpt-5"
    assert existing.priority == 3
    assert existing.api_key_encrypted == "old-key"  # not clobbered


def test_upsert_rejects_unknown_provider_name():
    client = _make_client(_FakeSession([]))
    resp = client.put(
        "/api/admin/llm/providers/cohere",
        json={
            "display_name": "Cohere",
            "default_model": "command-r",
            "api_key": "x",
        },
    )
    assert resp.status_code == 400
    assert "Unknown provider" in resp.json()["detail"]


def test_delete_returns_404_when_missing():
    client = _make_client(_FakeSession([]))
    resp = client.delete("/api/admin/llm/providers/anthropic")
    assert resp.status_code == 404


def test_delete_removes_existing():
    row = _make_row("openai")
    session = _FakeSession([row])
    client = _make_client(session)
    resp = client.delete("/api/admin/llm/providers/openai")
    assert resp.status_code == 200
    assert resp.json() == {"deleted": "openai"}
    assert row in session.deleted
    assert session.committed


# ──────────────────────────────────────────────────────────────────────────
# Live model proxy
# ──────────────────────────────────────────────────────────────────────────


def _mock_httpx_response(status_code: int, json_body: dict):
    resp = SimpleNamespace()
    resp.status_code = status_code
    resp.json = lambda: json_body
    resp.raise_for_status = lambda: None
    return resp


def test_models_proxy_anthropic():
    row = _make_row("anthropic", key="sk-anth")
    session = _FakeSession([row])
    client = _make_client(session)

    fake_resp = _mock_httpx_response(
        200,
        {
            "data": [
                {"id": "claude-opus-4-7", "display_name": "Opus 4.7", "type": "model"},
                {"id": "claude-sonnet-4-6", "display_name": "Sonnet 4.6"},
            ]
        },
    )
    with (
        patch(
            "app.api.endpoints.admin_llm.httpx.AsyncClient.__aenter__",
            new=AsyncMock(return_value=SimpleNamespace(get=AsyncMock(return_value=fake_resp))),
        ),
        patch(
            "app.api.endpoints.admin_llm.httpx.AsyncClient.__aexit__",
            new=AsyncMock(return_value=None),
        ),
    ):
        resp = client.get("/api/admin/llm/providers/anthropic/models")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["provider"] == "anthropic"
    assert {m["id"] for m in body["models"]} == {
        "claude-opus-4-7",
        "claude-sonnet-4-6",
    }


def test_models_proxy_openai_filters_chat_models():
    row = _make_row("openai", key="sk-openai")
    session = _FakeSession([row])
    client = _make_client(session)
    fake_resp = _mock_httpx_response(
        200,
        {
            "data": [
                {"id": "gpt-5"},
                {"id": "gpt-4.1"},
                {"id": "text-embedding-3-small"},  # filtered out
                {"id": "dall-e-3"},  # filtered out
                {"id": "o3-mini"},
                {"id": "whisper-1"},  # filtered out
            ]
        },
    )
    with (
        patch(
            "app.api.endpoints.admin_llm.httpx.AsyncClient.__aenter__",
            new=AsyncMock(return_value=SimpleNamespace(get=AsyncMock(return_value=fake_resp))),
        ),
        patch(
            "app.api.endpoints.admin_llm.httpx.AsyncClient.__aexit__",
            new=AsyncMock(return_value=None),
        ),
    ):
        resp = client.get("/api/admin/llm/providers/openai/models")
    assert resp.status_code == 200, resp.text
    ids = {m["id"] for m in resp.json()["models"]}
    assert ids == {"gpt-5", "gpt-4.1", "o3-mini"}


def test_models_proxy_gemini_strips_prefix_and_filters_method():
    row = _make_row("gemini", key="g-key")
    session = _FakeSession([row])
    client = _make_client(session)
    fake_resp = _mock_httpx_response(
        200,
        {
            "models": [
                {
                    "name": "models/gemini-2.5-flash",
                    "supportedGenerationMethods": ["generateContent"],
                    "displayName": "Gemini 2.5 Flash",
                },
                {
                    "name": "models/embedding-001",
                    "supportedGenerationMethods": ["embedContent"],  # filtered
                },
                {
                    "name": "models/gemini-2.5-pro",
                    "supportedGenerationMethods": ["generateContent"],
                },
            ]
        },
    )
    with (
        patch(
            "app.api.endpoints.admin_llm.httpx.AsyncClient.__aenter__",
            new=AsyncMock(return_value=SimpleNamespace(get=AsyncMock(return_value=fake_resp))),
        ),
        patch(
            "app.api.endpoints.admin_llm.httpx.AsyncClient.__aexit__",
            new=AsyncMock(return_value=None),
        ),
    ):
        resp = client.get("/api/admin/llm/providers/gemini/models")
    assert resp.status_code == 200, resp.text
    ids = {m["id"] for m in resp.json()["models"]}
    assert ids == {"gemini-2.5-flash", "gemini-2.5-pro"}


def test_models_proxy_400_when_provider_has_no_key():
    row = _make_row("anthropic", key="")
    row.api_key_encrypted = None
    session = _FakeSession([row])
    client = _make_client(session)
    resp = client.get("/api/admin/llm/providers/anthropic/models")
    assert resp.status_code == 400
    assert "no API key" in resp.json()["detail"]


def test_models_proxy_400_for_unknown_provider():
    client = _make_client(_FakeSession([]))
    resp = client.get("/api/admin/llm/providers/cohere/models")
    assert resp.status_code == 400


def test_upsert_rejects_deepseek():
    """DeepSeek was REMOVED from the clinical chain on 2026-07-27 (owner
    decision). The admin API must reject it rather than accept a row the plan
    factory will never build — an accepted-but-inert provider is a silent
    failure: the screen says configured, and nothing changes.
    """
    client = _make_client(_FakeSession([]))
    r = client.put(
        "/api/admin/llm/providers/deepseek",
        json={
            "display_name": "DeepSeek",
            "default_model": "deepseek-chat",
            "api_key": "sk-deepseek-test",
            "is_enabled": True,
            "priority": 1,
        },
    )
    assert r.status_code == 400, r.text
    assert "deepseek" in r.text.lower()
