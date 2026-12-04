"""§9 delivery state machine (v1096).

The audit finding: `_send_fcm` returning False left the row at `pending`
forever — identical to a row never attempted — so a push-provider outage was
invisible in PostgreSQL and iOS delivery (an APNS stub) was indistinguishable
from success. These tests pin the distinction that fix rests on:

    skipped  = we CHOSE not to push        (quiet hours, cap, in-app only)
    failed   = we TRIED and could not      (provider rejected, no retries left)
    retrying = we TRIED and will try again (transient fault)

Conflating the first two is what made an outage unqueryable.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.notification_service import (
    MAX_DELIVERY_ATTEMPTS,
    NotificationService,
    PushOutcome,
    _is_retryable_status,
)


@pytest.fixture
def service():
    return NotificationService(MagicMock())


def _row():
    """A notification row stub with the delivery columns unset."""
    n = MagicMock()
    n.delivery_attempts = 0
    n.delivery_state = "queued"
    n.delivery_error = None
    n.status = "pending"
    return n


class TestRetryClassification:
    @pytest.mark.parametrize("code", [429, 500, 502, 503])
    def test_transient_statuses_are_retryable(self, code):
        assert _is_retryable_status(code) is True

    @pytest.mark.parametrize("code", [400, 401, 403, 404, 410])
    def test_client_errors_are_not_retryable(self, code):
        """A dead token or bad payload fails identically on every retry."""
        assert _is_retryable_status(code) is False


class TestApplyOutcome:
    def test_success_marks_sent_and_clears_error(self, service):
        n = _row()
        n.delivery_error = "previous failure"
        service._apply_outcome(n, PushOutcome(True, "fcm"))

        assert n.delivery_state == "sent"
        assert n.status == "sent"
        assert n.sent_at is not None
        assert n.delivery_error is None
        assert n.delivery_attempts == 1

    def test_retryable_failure_parks_at_retrying(self, service):
        n = _row()
        service._apply_outcome(n, PushOutcome(False, "fcm", "http_503", retryable=True))

        assert n.delivery_state == "retrying"
        assert n.delivery_error == "http_503"
        assert n.status == "pending"  # read axis untouched

    def test_non_retryable_failure_goes_straight_to_failed(self, service):
        n = _row()
        service._apply_outcome(n, PushOutcome(False, "apns", "http_410", retryable=False))

        assert n.delivery_state == "failed"

    def test_retryable_failure_becomes_failed_once_attempts_exhausted(self, service):
        n = _row()
        n.delivery_attempts = MAX_DELIVERY_ATTEMPTS - 1
        service._apply_outcome(n, PushOutcome(False, "fcm", "http_500", retryable=True))

        assert n.delivery_attempts == MAX_DELIVERY_ATTEMPTS
        assert n.delivery_state == "failed"

    def test_attempts_accumulate_across_retries(self, service):
        n = _row()
        for _ in range(2):
            service._apply_outcome(n, PushOutcome(False, "fcm", "http_500", retryable=True))
        assert n.delivery_attempts == 2


class TestSkippedIsNotFailure:
    def test_skip_records_reason_and_is_not_a_failure(self, service):
        """The core §9 distinction: a suppressed push is not an outage."""
        n = _row()
        service._mark_skipped(n, "quiet_hours")

        assert n.delivery_state == "skipped"
        assert n.delivery_state != "failed"
        assert n.delivery_error == "quiet_hours"
        assert n.delivery_channel == "in_app"

    def test_skip_does_not_consume_a_delivery_attempt(self, service):
        n = _row()
        service._mark_skipped(n, "daily_cap")
        assert n.delivery_attempts == 0


class TestApnsNoLongerSilent:
    @pytest.mark.asyncio
    async def test_unconfigured_apns_fails_explicitly(self, service):
        """Was a stub returning False; must now be an explicit failure.

        Non-retryable on purpose — retrying a missing credential can never
        succeed, and parking it at `failed` is what makes unconfigured iOS
        push visible in a query instead of looking like a delivered push.
        """
        from app.services import notification_service as ns

        with (
            patch.object(ns.settings, "APNS_AUTH_KEY_PATH", ""),
            patch.object(ns.settings, "APNS_KEY_ID", ""),
            patch.object(ns.settings, "APNS_TEAM_ID", ""),
            patch.object(ns.settings, "APNS_BUNDLE_ID", ""),
        ):
            outcome = await service._send_apns("devicetoken", "T", "B")

        assert outcome.ok is False
        assert outcome.channel == "apns"
        assert outcome.error == "apns_not_configured"
        assert outcome.retryable is False

    @pytest.mark.asyncio
    async def test_apns_success_reports_its_own_channel(self, service):
        """A delivered iOS push must be attributed to apns, not fcm."""
        from app.services import notification_service as ns

        resp = MagicMock()
        resp.status_code = 200

        with (
            patch.object(ns, "_apns_provider_token", return_value="jwt"),
            patch.object(ns.settings, "APNS_BUNDLE_ID", "uz.uzcure.app"),
            patch.object(ns.settings, "APNS_USE_SANDBOX", False),
            patch("httpx.AsyncClient") as MockClient,
        ):
            client = AsyncMock()
            client.post = AsyncMock(return_value=resp)
            client.__aenter__ = AsyncMock(return_value=client)
            client.__aexit__ = AsyncMock(return_value=None)
            MockClient.return_value = client

            outcome = await service._send_apns("devicetoken", "T", "B")

        assert outcome.ok is True
        assert outcome.channel == "apns"

    @pytest.mark.asyncio
    async def test_apns_gone_is_permanent(self, service):
        """410 means Apple retired the token — retrying is pointless."""
        from app.services import notification_service as ns

        resp = MagicMock()
        resp.status_code = 410
        resp.text = "BadDeviceToken"

        with (
            patch.object(ns, "_apns_provider_token", return_value="jwt"),
            patch.object(ns.settings, "APNS_BUNDLE_ID", "uz.uzcure.app"),
            patch.object(ns.settings, "APNS_USE_SANDBOX", False),
            patch("httpx.AsyncClient") as MockClient,
        ):
            client = AsyncMock()
            client.post = AsyncMock(return_value=resp)
            client.__aenter__ = AsyncMock(return_value=client)
            client.__aexit__ = AsyncMock(return_value=None)
            MockClient.return_value = client

            outcome = await service._send_apns("devicetoken", "T", "B")

        assert outcome.ok is False
        assert outcome.retryable is False

    @pytest.mark.asyncio
    async def test_apns_transport_error_is_retryable(self, service):
        from app.services import notification_service as ns

        with (
            patch.object(ns, "_apns_provider_token", return_value="jwt"),
            patch.object(ns.settings, "APNS_BUNDLE_ID", "uz.uzcure.app"),
            patch("httpx.AsyncClient", side_effect=OSError("connection reset")),
        ):
            outcome = await service._send_apns("devicetoken", "T", "B")

        assert outcome.ok is False
        assert outcome.retryable is True
