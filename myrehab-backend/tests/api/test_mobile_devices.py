"""The wire contract the shipped handset actually speaks.

Mobile FCM spec v1.0 §4 pins the path, the trailing slash, the `platform`
vocabulary and the response shapes into the Android build — they cannot be
renegotiated from this side without shipping a new APK. Every assertion here
guards a value that was wrong before, and each one on its own is enough to
make push silently do nothing:

* the trailing slash (the app is served by an app built `redirect_slashes=False`),
* `platform: "android"` (the service speaks `fcm` / `apns`),
* `channel_id` (§11: absent it, Android drops the notification once the app is
  closed — the "works when open, silent when closed" report),
* `route` (the app navigates by this key; `deep_link` is the clinician web app's).
"""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user
from app.api.endpoints import mobile_devices
from app.db.database import get_db
from app.services import notification_service
from app.services.notification_service import (
    _ANDROID_NOTIFICATION,
    _MOBILE_ROUTES,
    NotificationService,
)


@pytest.fixture
def registrations(monkeypatch):
    """Capture what the endpoint hands the push-token service."""
    calls = {"registered": [], "cleared": []}
    monkeypatch.setattr(
        mobile_devices,
        "register_push_token",
        lambda db, user_id, token, platform: calls["registered"].append(
            (user_id, token, platform)
        ),
    )
    monkeypatch.setattr(
        mobile_devices,
        "clear_push_token",
        lambda db, user_id: calls["cleared"].append(user_id),
    )
    return calls


@pytest.fixture
def client():
    app = FastAPI(redirect_slashes=False)  # as the mobile service is built
    app.include_router(mobile_devices.router, prefix="/api")

    def _db():
        yield object()

    async def _user():
        return SimpleNamespace(id=42, role="patient")

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = _user
    return TestClient(app)


# ── §4.1 register ──────────────────────────────────────────────────────


class TestRegisterDevice:
    def test_the_exact_path_the_app_calls_resolves(self, client, registrations):
        # The whole outage: this 404'd, so no token was ever stored.
        response = client.post(
            "/api/notifications/devices/",
            json={"token": "fJpixxw5T9GaL9G0dwuqZv:APA91bG", "platform": "android"},
        )
        assert response.status_code == 200, response.text
        assert response.json() == {"success": True}

    def test_without_the_trailing_slash_it_is_a_404_not_a_redirect(self, client):
        # Locks the slash in. A 307 here would turn the app's POST into a GET.
        assert client.post("/api/notifications/devices", json={"token": "t"}).status_code == 404

    def test_android_and_ios_map_to_push_providers(self, client, registrations):
        client.post("/api/notifications/devices/", json={"token": "a", "platform": "android"})
        client.post("/api/notifications/devices/", json={"token": "b", "platform": "iOS"})
        assert registrations["registered"] == [(42, "a", "fcm"), (42, "b", "apns")]

    def test_platform_defaults_to_android(self, client, registrations):
        client.post("/api/notifications/devices/", json={"token": "a"})
        assert registrations["registered"] == [(42, "a", "fcm")]

    def test_provider_names_still_work(self, client, registrations):
        client.post("/api/notifications/devices/", json={"token": "a", "platform": "fcm"})
        assert registrations["registered"] == [(42, "a", "fcm")]

    def test_unknown_platform_is_passed_through_for_the_service_to_reject(
        self, client, registrations
    ):
        # NOT coerced to android: filing an unknown platform as FCM would store
        # a token that can never deliver and fail silently months later.
        client.post("/api/notifications/devices/", json={"token": "a", "platform": "web"})
        assert registrations["registered"] == [(42, "a", "web")]


# ── §4.2 unregister ────────────────────────────────────────────────────


class TestUnregisterDevice:
    def test_delete_with_a_body_returns_204(self, client, registrations):
        response = client.request(
            "DELETE", "/api/notifications/devices/", json={"token": "fJpixxw5"}
        )
        assert response.status_code == 204
        assert registrations["cleared"] == [42]

    def test_delete_without_a_body_still_unregisters(self, client, registrations):
        # §4.2 warns some HTTP stacks drop a DELETE body. A logout that fails
        # to unregister leaves the next holder of the handset receiving the
        # previous patient's notifications.
        assert client.delete("/api/notifications/devices/").status_code == 204
        assert registrations["cleared"] == [42]


# ── §6 deep link + §11 android config ──────────────────────────────────


class TestPushPayload:
    def _notif(self, notification_type):
        return SimpleNamespace(
            id=9,
            deep_link="/patients/12",
            notification_type=notification_type,
            category="clinical",
            priority="high",
        )

    def test_mapped_type_carries_the_tab_route_the_app_navigates_by(self):
        data = NotificationService._push_data(self._notif("doctor_message_to_patient"))
        assert data["route"] == "/tab-inbox"
        # deep_link is the clinician WEB route and is not a substitute.
        assert data["deep_link"] == "/patients/12"

    def test_unmapped_type_sends_no_route_at_all(self):
        # The app ignores an unknown route; omitting it opens the last screen,
        # which beats forcing the wrong tab.
        assert "route" not in NotificationService._push_data(self._notif("doctor_reward_period"))

    def test_every_route_is_one_the_app_accepts(self):
        # Mobile FCM spec §6: anything outside this set is silently dropped.
        assert set(_MOBILE_ROUTES.values()) <= {
            "/",
            "/tab-second",
            "/tab-third",
            "/tab-inbox",
            "/tab-more",
            "/safety-check",
        }

    def test_every_data_value_is_a_string(self):
        # FCM rejects the whole message if any data value is a number or bool.
        data = NotificationService._push_data(self._notif("task_reminder"))
        assert all(isinstance(v, str) for v in data.values()), data

    def test_android_config_names_the_channel_the_app_registered(self):
        assert _ANDROID_NOTIFICATION == {
            "channel_id": "uzcure_default",
            "icon": "ic_notification",
            "color": "#155EEF",
        }


class TestFcmV1Wire:
    """The android block must reach FCM, not merely exist as a constant."""

    def _send(self, monkeypatch, data):
        sent = {}

        class _Resp:
            status_code = 200
            text = ""

        class _FakeClient:
            def __init__(self, *a, **k):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def post(self, url, headers=None, json=None):
                sent["url"] = url
                sent["json"] = json
                return _Resp()

        monkeypatch.setattr(
            notification_service, "_fcm_credentials", lambda: SimpleNamespace(token="tok")
        )
        monkeypatch.setattr(notification_service.httpx, "AsyncClient", _FakeClient)

        service = NotificationService(db=None)
        outcome = asyncio.run(
            service._send_fcm_v1("device-token", "Title", "Body", "uzcure-mobile", data)
        )
        assert outcome.ok, outcome
        return sent["json"]["message"]

    def test_every_message_carries_the_channel_icon_and_colour(self, monkeypatch):
        message = self._send(monkeypatch, {"route": "/", "priority": "normal"})
        assert message["android"]["notification"] == _ANDROID_NOTIFICATION
        assert message["data"]["route"] == "/"

    def test_a_message_with_no_data_still_carries_the_channel(self, monkeypatch):
        # Regression: the android block used to be built only inside `if data`.
        message = self._send(monkeypatch, None)
        assert message["android"]["notification"]["channel_id"] == "uzcure_default"

    def test_critical_keeps_high_priority_alongside_the_channel(self, monkeypatch):
        message = self._send(monkeypatch, {"priority": "critical"})
        assert message["android"]["priority"] == "high"
        assert message["android"]["notification"]["channel_id"] == "uzcure_default"
        assert message["apns"]["headers"]["apns-priority"] == "10"
