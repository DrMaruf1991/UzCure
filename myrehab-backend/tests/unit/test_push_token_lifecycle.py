"""FCM token lifecycle: registration, reassignment, and death.

Three defects this pins, all of which were silent:

1. Nothing on the mobile service could write `push_token`, so every mobile
   push took the `no_push_token` skip branch.
2. A dead token (app uninstalled) stayed in the row forever, so every later
   push for that user landed in `delivery_state='failed'` — the signal that is
   supposed to mean "the provider is down".
3. A handset handed to a second account kept delivering the first account's
   notifications, because FCM reissues the same token to that installation.
   For a health app that is PHI going to the wrong person.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.services.notification_service import (
    NotificationService,
    PushOutcome,
    _is_dead_token_response,
)
from app.services.push_tokens import MAX_TOKEN_LENGTH, register_push_token


class _FakeQuery:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *_args, **_kwargs):
        return self

    def all(self):
        return self._rows

    def first(self):
        return self._rows[0] if self._rows else None


class _FakeDb:
    """Minimal Session stand-in: register_push_token only queries prefs."""

    def __init__(self, rows=None):
        self.rows = rows or []
        self.committed = False
        self.added = []

    def query(self, *_a, **_kw):
        return _FakeQuery(self.rows)

    def add(self, obj):
        self.added.append(obj)

    def flush(self):
        pass

    def commit(self):
        self.committed = True


def _prefs(user_id, token=None, platform=None):
    p = MagicMock()
    p.user_id = user_id
    p.push_token = token
    p.push_platform = platform
    return p


class TestRegistrationValidation:
    """Trust-boundary validation — never simplified away."""

    @pytest.mark.parametrize("bad", ["", "   ", None])
    def test_empty_token_rejected(self, bad):
        with pytest.raises(HTTPException) as exc:
            register_push_token(_FakeDb(), 1, bad, "fcm")
        assert exc.value.status_code == 422

    def test_overlong_token_rejected(self):
        """String(500) would otherwise truncate into a token that never
        delivers, with no error anywhere."""
        with pytest.raises(HTTPException) as exc:
            register_push_token(_FakeDb(), 1, "x" * (MAX_TOKEN_LENGTH + 1), "fcm")
        assert exc.value.status_code == 422

    @pytest.mark.parametrize("bad", ["android", "gcm", "web", "FCM;drop"])
    def test_unknown_platform_rejected(self, bad):
        """`platform` selects the provider branch in _deliver; an unknown
        value would silently fall through to FCM."""
        with pytest.raises(HTTPException) as exc:
            register_push_token(_FakeDb(), 1, "tok", bad)
        assert exc.value.status_code == 422

    def test_apns_rejected_while_ios_unconfigured(self):
        """Loud at registration beats silent at push time."""
        with patch("app.services.push_tokens.settings") as s:
            s.APNS_BUNDLE_ID = ""
            with pytest.raises(HTTPException) as exc:
                register_push_token(_FakeDb(), 1, "tok", "apns")
        assert exc.value.status_code == 422
        assert "iOS" in exc.value.detail

    def test_platform_is_normalised(self):
        db = _FakeDb(rows=[_prefs(1)])
        register_push_token(db, 1, "  tok  ", "FCM")
        assert db.rows[0].push_token == "tok"
        assert db.rows[0].push_platform == "fcm"
        assert db.committed


class TestTokenReassignment:
    def test_token_is_stripped_from_the_previous_owner(self):
        """The whole point: user 2 registering user 1's handset token must
        leave user 1 unable to receive on it."""
        previous = _prefs(1, token="shared-handset", platform="fcm")
        current = _prefs(2)
        db = _FakeDb(rows=[previous, current])

        # _FakeQuery is filter-blind, so drive the two lookups explicitly.
        with patch("app.services.push_tokens.prefs_for", return_value=current):
            db.rows = [previous]
            register_push_token(db, 2, "shared-handset", "fcm")

        assert previous.push_token is None
        assert previous.push_platform is None
        assert current.push_token == "shared-handset"


class TestDeadTokenDetection:
    @pytest.mark.parametrize(
        "status,body",
        [
            (404, ""),
            (400, '{"error":{"status":"UNREGISTERED"}}'),
            (403, '{"error":{"status":"SENDER_ID_MISMATCH"}}'),
        ],
    )
    def test_provider_says_token_is_finished(self, status, body):
        assert _is_dead_token_response(status, body) is True

    @pytest.mark.parametrize(
        "status,body",
        [
            (400, '{"error":{"status":"INVALID_ARGUMENT"}}'),
            (500, "internal"),
            (429, "quota"),
            (200, "ok"),
        ],
    )
    def test_our_own_faults_do_not_kill_the_token(self, status, body):
        """A malformed payload is OUR bug. Wiping the user's token for it
        would turn one bad release into permanent, silent push loss."""
        assert _is_dead_token_response(status, body) is False


class TestDeliverClearsDeadTokens:
    @pytest.mark.asyncio
    async def test_dead_token_is_cleared_on_the_delivery_path(self):
        svc = NotificationService(MagicMock())
        prefs = _prefs(7, token="dead-token", platform="fcm")
        svc._send_fcm = AsyncMock(
            return_value=PushOutcome(
                False, "fcm", "http_404", retryable=False, token_dead=True
            )
        )

        outcome = await svc._deliver(prefs, "t", "b")

        assert outcome.ok is False
        assert prefs.push_token is None
        assert prefs.push_platform is None

    @pytest.mark.asyncio
    async def test_transient_failure_keeps_the_token(self):
        """A 503 must not cost the user their registration."""
        svc = NotificationService(MagicMock())
        prefs = _prefs(7, token="live-token", platform="fcm")
        svc._send_fcm = AsyncMock(
            return_value=PushOutcome(False, "fcm", "http_503", retryable=True)
        )

        await svc._deliver(prefs, "t", "b")

        assert prefs.push_token == "live-token"

    @pytest.mark.asyncio
    async def test_missing_credentials_never_clears_tokens(self):
        """`fcm_not_configured` is non-retryable but is OUR misconfiguration.
        Treating it as a dead token would wipe every user's registration on a
        bad deploy."""
        svc = NotificationService(MagicMock())
        prefs = _prefs(7, token="live-token", platform="fcm")
        svc._send_fcm = AsyncMock(
            return_value=PushOutcome(False, "fcm", "fcm_not_configured", retryable=False)
        )

        await svc._deliver(prefs, "t", "b")

        assert prefs.push_token == "live-token"


class TestPushDataPayload:
    def test_every_value_is_a_string(self):
        """FCM rejects a `data` map containing non-string values outright."""
        n = MagicMock()
        n.id = 42
        n.deep_link = "/patient/plan/9"
        n.notification_type = "plan_revised"
        n.category = "review"
        n.priority = "normal"

        data = NotificationService._push_data(n)

        assert all(isinstance(v, str) for v in data.values()), data
        assert data["notification_id"] == "42"
        assert data["deep_link"] == "/patient/plan/9"

    def test_nulls_become_empty_strings_not_none(self):
        n = MagicMock()
        n.id = 1
        n.deep_link = None
        n.notification_type = None
        n.category = None
        n.priority = None

        data = NotificationService._push_data(n)

        assert all(isinstance(v, str) for v in data.values()), data
