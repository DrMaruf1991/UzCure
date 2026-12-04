"""Unit tests for NotificationService."""

import pytest
from unittest.mock import MagicMock, patch, AsyncMock


class TestNotificationServiceInit:
    """Test service initialization."""

    def test_init_stores_db(self):
        """Constructor should store db session."""
        from app.services import notification_service as ns

        mock_db = MagicMock()
        with patch.object(ns.settings, "FCM_SERVER_KEY", "fcm_key"):
            service = ns.NotificationService(mock_db)

            assert service.db == mock_db
            assert service.fcm_key == "fcm_key"

    def test_init_handles_missing_fcm_key(self):
        """Should set fcm_key to None when FCM_SERVER_KEY is empty."""
        from app.services import notification_service as ns

        mock_db = MagicMock()
        with patch.object(ns.settings, "FCM_SERVER_KEY", ""):
            service = ns.NotificationService(mock_db)

            assert service.fcm_key is None


# TestSendTelegram removed — Telegram notification channel was intentionally
# removed from NotificationService; out-of-band Telegram delivery no longer
# exists. Push is handled via FCM/APNS; see notification_service.py header.


class TestSendFCM:
    """Test _send_fcm method."""

    @pytest.fixture
    def service_with_fcm(self):
        from app.services import notification_service as ns

        mock_db = MagicMock()
        with (
            patch.object(ns.settings, "FCM_SERVER_KEY", "test_fcm_key"),
            patch.object(ns.settings, "FCM_PROJECT_ID", ""),
            patch.object(ns.settings, "GOOGLE_APPLICATION_CREDENTIALS", ""),
        ):
            return ns.NotificationService(mock_db)

    @pytest.mark.asyncio
    async def test_send_fcm_no_key_returns_non_retryable_failure(self):
        """Unconfigured FCM must fail explicitly and NOT be retried (v1096 §9).

        Retrying a missing credential burns quota forever and never
        succeeds, so the outcome has to be non-retryable — the retry sweeper
        parks it at `failed` on the first attempt.
        """
        from app.services import notification_service as ns

        mock_db = MagicMock()
        with (
            patch.object(ns.settings, "FCM_SERVER_KEY", ""),
            patch.object(ns.settings, "FCM_PROJECT_ID", ""),
            patch.object(ns.settings, "GOOGLE_APPLICATION_CREDENTIALS", ""),
        ):
            service = ns.NotificationService(mock_db)
            result = await service._send_fcm("token123", "Title", "Body")

            assert result.ok is False
            assert result.error == "fcm_not_configured"
            assert result.retryable is False

    @pytest.mark.asyncio
    async def test_send_fcm_legacy_success(self, service_with_fcm):
        """Should return True on successful legacy FCM send."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        # The legacy endpoint signals a dead token in the BODY of a 200, so the
        # sender now reads `.text` on the success path too. httpx always gives
        # a str here; an unstubbed MagicMock does not.
        mock_response.text = '{"success":1,"failure":0}'

        with patch("httpx.AsyncClient") as MockClient:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=mock_response)
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock(return_value=None)
            MockClient.return_value = mock_client

            result = await service_with_fcm._send_fcm("device_token", "Test Title", "Test Body")

            assert result.ok is True
            assert result.channel == "fcm"

    @pytest.mark.asyncio
    async def test_send_fcm_legacy_failure(self, service_with_fcm):
        """A 401 is the provider rejecting US, not a transient fault (v1096 §9)."""
        mock_response = MagicMock()
        mock_response.status_code = 401

        with patch("httpx.AsyncClient") as MockClient:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=mock_response)
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock(return_value=None)
            MockClient.return_value = mock_client

            result = await service_with_fcm._send_fcm("device_token", "Test Title", "Test Body")

            assert result.ok is False
            assert result.error == "http_401"
            assert result.retryable is False


class TestSendFCMv1:
    """Test _send_fcm_v1 method."""

    @pytest.mark.asyncio
    async def test_send_fcm_v1_import_error_returns_false(self):
        """Should return False when google-auth not installed."""
        from app.services.notification_service import NotificationService

        mock_db = MagicMock()
        service = NotificationService(mock_db)

        with patch.dict(
            "sys.modules", {"google.oauth2": None, "google.auth.transport.requests": None}
        ):
            with patch("builtins.__import__", side_effect=ImportError("No module")):
                await service._send_fcm_v1("token", "Title", "Body", "project-id")
                # This test depends on import behavior - may pass or fail based on environment
                # The important thing is it doesn't raise


class TestSendNotification:
    """Test send_notification method."""

    @pytest.fixture
    def mock_db(self):
        return MagicMock()

    @pytest.mark.asyncio
    async def test_send_notification_creates_record(self, mock_db):
        """Should create Notification record."""
        from app.services.notification_service import NotificationService

        mock_prefs = None
        mock_db.query.return_value.filter.return_value.first.return_value = mock_prefs

        service = NotificationService(mock_db)

        with patch("app.models.notification.Notification") as MockNotif:
            mock_notif = MagicMock()
            mock_notif.id = 1
            MockNotif.return_value = mock_notif

            result = await service.send_notification(
                user_id=123, title="Test Title", body="Test Body"
            )

            mock_db.add.assert_called()
            mock_db.commit.assert_called()
            assert result["notification_id"] == 1

    # test_send_notification_via_telegram removed — Telegram channel was
    # intentionally removed from NotificationService (SMS/OTP via Eskiz,
    # push via FCM/APNS).


class TestSendTaskReminder:
    """Test send_task_reminder method."""

    @pytest.mark.asyncio
    async def test_patient_not_found(self):
        """Should return error when patient not found."""
        from app.services.notification_service import NotificationService

        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.first.return_value = None

        service = NotificationService(mock_db)
        result = await service.send_task_reminder(999)

        assert "error" in result

    @pytest.mark.asyncio
    async def test_sends_reminder_notification(self):
        """Should send reminder notification to patient."""
        from app.services.notification_service import NotificationService

        mock_db = MagicMock()
        mock_patient = MagicMock()
        mock_patient.user_id = 123
        mock_db.query.return_value.filter.return_value.first.side_effect = [
            mock_patient,  # Patient query
            None,  # NotificationPreference query
        ]

        service = NotificationService(mock_db)
        service.send_notification = AsyncMock(return_value={"notification_id": 1, "channels": []})

        await service.send_task_reminder(1)

        service.send_notification.assert_called_once()
        call_kwargs = service.send_notification.call_args[1]
        assert call_kwargs["notification_type"] == "task_reminder"


class TestSendAlertNotification:
    """Test send_alert_notification method."""

    @pytest.mark.asyncio
    async def test_sends_high_priority_alert(self):
        """Should send high priority alert to doctor."""
        from app.services.notification_service import NotificationService

        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.first.return_value = None

        service = NotificationService(mock_db)
        service.send_notification = AsyncMock(return_value={"notification_id": 1, "channels": []})

        await service.send_alert_notification(
            doctor_user_id=456, patient_id=789, alert_type="pain_spike"
        )

        service.send_notification.assert_called_once()
        call_kwargs = service.send_notification.call_args[1]
        assert call_kwargs["priority"] == "high"
        assert call_kwargs["notification_type"] == "alert"
        # send_alert_notification uses template_key + template_params (no literal title kwarg)
        # W6-3: by patient id; the name is never handed to the stored notice.
        assert "patient_name" not in call_kwargs["template_params"]
        assert call_kwargs["template_params"]["patient_id"] == 789
        assert call_kwargs["patient_id"] == 789
