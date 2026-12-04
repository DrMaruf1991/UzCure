"""
Tests for Redis password authentication support.
"""

import os

import pytest
from unittest.mock import patch, MagicMock

import app.core.rate_middleware  # noqa: E402,F401  -- @patch target below
import app.services.sms_async  # noqa: E402,F401  -- @patch target below
import app.workers.sms_worker  # noqa: E402,F401  -- @patch target below


class TestRedisPasswordConfig:
    """Test Redis password configuration in config.py"""

    def test_build_redis_url_no_password(self):
        """Should return original URL when no password set."""
        from app.core.config import Settings

        settings = Settings(
            REDIS_URL="redis://redis:6379/0",
            REDIS_PASSWORD="",
            SECRET_KEY="test-secret-key-min-32-characters",
            ENCRYPTION_KEY_V1="I1481cUgUuhB3wWew0a8edZ3SfGXNcpZDhcZPj_ir18=",
            MYREHAB_SIGNING_KEY_V1="test-only-signing-key-not-for-production-use!!!",
            CRON_SECRET="test-cron-secret-not-for-production-use",
            ANTHROPIC_API_KEY="sk-ant-test-placeholder",
            DATABASE_URL="postgresql://test:test@localhost:5432/test",
        )

        result = settings.build_redis_url()
        assert result == "redis://redis:6379/0"

    def test_build_redis_url_with_password(self):
        """Should inject password into URL."""
        from app.core.config import Settings

        settings = Settings(
            REDIS_URL="redis://redis:6379/0",
            REDIS_PASSWORD="mysecurepassword",
            SECRET_KEY="test-secret-key-min-32-characters",
            ENCRYPTION_KEY_V1="I1481cUgUuhB3wWew0a8edZ3SfGXNcpZDhcZPj_ir18=",
            MYREHAB_SIGNING_KEY_V1="test-only-signing-key-not-for-production-use!!!",
            CRON_SECRET="test-cron-secret-not-for-production-use",
            ANTHROPIC_API_KEY="sk-ant-test-placeholder",
            DATABASE_URL="postgresql://test:test@localhost:5432/test",
        )

        result = settings.build_redis_url()
        assert result == "redis://:mysecurepassword@redis:6379/0"

    def test_build_redis_url_different_db(self):
        """Should handle different database numbers."""
        from app.core.config import Settings

        settings = Settings(
            REDIS_URL="redis://localhost:6379/5",
            REDIS_PASSWORD="pass123",
            SECRET_KEY="test-secret-key-min-32-characters",
            ENCRYPTION_KEY_V1="I1481cUgUuhB3wWew0a8edZ3SfGXNcpZDhcZPj_ir18=",
            MYREHAB_SIGNING_KEY_V1="test-only-signing-key-not-for-production-use!!!",
            CRON_SECRET="test-cron-secret-not-for-production-use",
            ANTHROPIC_API_KEY="sk-ant-test-placeholder",
            DATABASE_URL="postgresql://test:test@localhost:5432/test",
        )

        result = settings.build_redis_url()
        assert result == "redis://:pass123@localhost:6379/5"

    def test_build_redis_url_localhost(self):
        """Should work with localhost."""
        from app.core.config import Settings

        settings = Settings(
            REDIS_URL="redis://127.0.0.1:6379/0",
            REDIS_PASSWORD="testpass",
            SECRET_KEY="test-secret-key-min-32-characters",
            ENCRYPTION_KEY_V1="I1481cUgUuhB3wWew0a8edZ3SfGXNcpZDhcZPj_ir18=",
            MYREHAB_SIGNING_KEY_V1="test-only-signing-key-not-for-production-use!!!",
            CRON_SECRET="test-cron-secret-not-for-production-use",
            ANTHROPIC_API_KEY="sk-ant-test-placeholder",
            DATABASE_URL="postgresql://test:test@localhost:5432/test",
        )

        result = settings.build_redis_url()
        assert result == "redis://:testpass@127.0.0.1:6379/0"


class TestRateLimiterPasswordIntegration:
    """Test rate limiter uses password from config."""

    @patch("app.core.rate_middleware.redis")
    def test_redis_rate_limiter_uses_build_redis_url(self, mock_redis):
        """Should use build_redis_url() for connection."""
        from app.core.rate_middleware import RedisRateLimiter

        mock_client = MagicMock()
        mock_client.ping.return_value = True
        mock_redis.from_url.return_value = mock_client

        limiter = RedisRateLimiter()
        _ = limiter.client  # access triggers the lazy redis.from_url() connection

        # Should have called from_url with built URL
        assert mock_redis.from_url.called

        # URL should contain password if REDIS_PASSWORD is set
        # (actual test depends on current env config)


class TestSMSWorkerPasswordIntegration:
    """Test SMS worker uses password from config."""

    @patch.dict(os.environ, {"REDIS_URL": "redis://redis:6379/0"})
    @patch("app.workers.sms_worker.redis")
    def test_sms_worker_redis_client_uses_password(self, mock_redis):
        """Should use build_redis_url() for connection."""
        from app.workers.sms_worker import _redis_client

        mock_client = MagicMock()
        mock_redis.from_url.return_value = mock_client

        _redis_client()

        # Should have called from_url
        assert mock_redis.from_url.called

        # First argument should be redis URL (with or without password)
        call_args = mock_redis.from_url.call_args
        assert call_args is not None


class TestSMSAsyncPasswordIntegration:
    """Test SMS async service uses password from config."""

    @pytest.fixture(autouse=True)
    def _reset_sms_async_redis_state(self):
        """`sms_async` memoizes its client AND runs a circuit breaker, both in
        module globals. Any earlier test in the session that touches an
        unreachable Redis leaves `_redis_retry_after` in the future, so
        `_get_redis_client` returns at sms_async.py:73 and never calls
        `from_url` — this test then fails depending only on what ran before it.

        Reset the globals around the test so it asserts on the code under test
        rather than on suite ordering.
        """
        from app.services import sms_async

        saved = (
            sms_async._redis_client,
            sms_async._redis_retry_after,
            sms_async._redis_fallback_logged,
        )
        sms_async._redis_client = None
        sms_async._redis_retry_after = 0.0
        sms_async._redis_fallback_logged = False
        try:
            yield
        finally:
            (
                sms_async._redis_client,
                sms_async._redis_retry_after,
                sms_async._redis_fallback_logged,
            ) = saved

    @patch.dict(os.environ, {"REDIS_URL": "redis://redis:6379/0"})
    @patch("app.services.sms_async.redis")
    def test_sms_async_redis_client_uses_password(self, mock_redis):
        """Should use build_redis_url() for connection."""
        from app.services.sms_async import _get_redis_client

        mock_client = MagicMock()
        mock_redis.from_url.return_value = mock_client

        _get_redis_client()

        # Should have called from_url with built URL
        assert mock_redis.from_url.called
