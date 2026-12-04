"""The native integration client uses separate web sessions and current CSRF transport."""
from __future__ import annotations

import asyncio
import json
import secrets

import pytest
import requests

from tests.integration import mdt_teleconsult_e2e_flow as flow


class Response:
    status_code = 200
    headers = {"content-type": "application/json"}

    def __init__(self, body):
        self.body = body
        self.text = json.dumps(body)

    def raise_for_status(self):
        pass

    def json(self):
        return self.body


class Session:
    def __init__(self, role):
        self.role = role
        self.cookies = requests.cookies.RequestsCookieJar()
        self.headers = {}
        self.calls = []
        self.closed = False

    def post(self, url, **kwargs):
        self.cookies.set("mr_at", secrets.token_urlsafe(24))
        self.cookies.set("mr_csrf", secrets.token_urlsafe(24))
        return Response({"token_type": "cookie", "role": self.role, "csrf_token": self.cookies.get("mr_csrf")})

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return Response({"actor": self.role})

    def close(self):
        self.closed = True


@pytest.fixture
def client(monkeypatch):
    cfg = flow.E2EConfig("http://127.0.0.1:8123", "ws://127.0.0.1:8123", "test",
                         "doctor", "", "patient", "", 31, 42)
    sessions = [Session("doctor"), Session("patient")]
    pending = iter(sessions)
    monkeypatch.setattr(requests, "Session", lambda: next(pending))
    monkeypatch.setattr(requests, "post", lambda *a, **k: pytest.fail("Login must retain an actor-specific cookie session"))
    value = flow.E2EClient(cfg)
    return value, sessions


def test_cookie_only_login_and_mutations_keep_each_actor_isolated(client):
    value, sessions = client
    doctor = value.login("doctor", secrets.token_urlsafe(24), expected_role="doctor")
    patient = value.login("patient", secrets.token_urlsafe(24), expected_role="patient")
    assert value.call("POST", "/api/mdt/notes", doctor, expected=200)[0] == {"actor": "doctor"}
    assert value.call("POST", "/api/teleconsult/book", patient, expected=200)[0] == {"actor": "patient"}
    for session in sessions:
        headers = session.calls[0][2]["headers"]
        assert headers["X-CSRF-Token"] == session.cookies.get("mr_csrf")
        assert "Authorization" not in headers
    assert sessions[0].calls[0][2]["headers"]["X-CSRF-Token"] != sessions[1].calls[0][2]["headers"]["X-CSRF-Token"]
    value.close()
    assert all(session.closed for session in sessions)


def test_role_mixup_is_refused_before_accepting_a_login(client):
    value, sessions = client
    sessions[0].role = "patient"
    with pytest.raises(AssertionError, match="role"):
        value.login("doctor", secrets.token_urlsafe(24), expected_role="doctor")
    assert not sessions[0].calls


def test_missing_csrf_cannot_fall_back_to_bearer_auth(client):
    value, sessions = client
    doctor = value.login("doctor", secrets.token_urlsafe(24), expected_role="doctor")
    sessions[0].cookies.clear()
    with pytest.raises(ValueError, match="CSRF"):
        value.call("POST", "/api/mdt/notes", doctor)
    assert not sessions[0].calls


def test_native_websocket_uses_supported_subprotocol_without_url_credentials(client, monkeypatch):
    import websockets

    value, sessions = client
    doctor = value.login("doctor", secrets.token_urlsafe(24), expected_role="doctor")
    seen = {}

    class Socket:
        subprotocol = "myrehab.bearer.v1"

        async def send(self, payload):
            assert json.loads(payload) == {"type": "ping"}

        async def recv(self):
            return '{"type":"pong"}'

    class Connection:
        async def __aenter__(self):
            return Socket()

        async def __aexit__(self, *args):
            pass

    def connect(url, **kwargs):
        seen.update(url=url, **kwargs)
        return Connection()

    monkeypatch.setattr(websockets, "connect", connect)
    asyncio.run(value.ws_handshake(doctor, 31))
    assert seen["url"] == "ws://127.0.0.1:8123/api/mdt/ws?team_id=31"
    assert seen["subprotocols"] == ["myrehab.bearer.v1", sessions[0].cookies.get("mr_at")]
