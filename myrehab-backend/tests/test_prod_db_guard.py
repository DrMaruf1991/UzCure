"""Guard: the truncating test harness must refuse to run against a real DB.

Root cause it locks down: the prior denylist matched only ``myrehab_dev`` / ``/prod``
and MISSED the production DB (name ``myrehab`` on ``*.postgres.database.azure.com``),
so TEST_DATABASE_URL=<prod> would have run the TRUNCATING harness against production.
"""

import pytest

# NOTE: `tests/` is a REGULAR package (tests/__init__.py, added in #322 to stop
# a site-packages `tests` module shadowing this one). A top-level
# `from conftest import ...` therefore no longer resolves and made this whole
# module fail COLLECTION — silently disabling the tests for the destructive-database
# guard. Import via the package path so the guard's own tests actually run (D-05).
from tests.conftest import _is_forbidden_test_db, assert_safe_destructive_target

# URLs carry NO embedded credentials on purpose: _is_forbidden_test_db parses only
# host + database name, and a "user:pass@host" fixture trips the secret scanner.


@pytest.mark.parametrize(
    "url",
    [
        # The real production URL shape — MUST be refused (was the hole).
        "postgresql://myrehab-pg.postgres.database.azure.com:5432/myrehab?sslmode=require",
        # Any managed Azure PG host is never a valid test target.
        "postgresql://myrehab-dev.postgres.database.azure.com:5432/myrehab_test",
        # Production DB name on any host.
        "postgresql://localhost:5432/myrehab",
        # Legacy markers still blocked.
        "postgresql://localhost:5432/myrehab_dev",
        # Fail closed: a test DB must self-identify with 'test' in the name.
        "postgresql://localhost:5432/mydb",
    ],
)
def test_forbidden_test_dbs_are_refused(url):
    assert _is_forbidden_test_db(url) is True


@pytest.mark.parametrize(
    "url",
    [
        # CI's dedicated test DB (localhost/myrehab_test).
        "postgresql://localhost:5432/myrehab_test",
        "postgresql://localhost:5432/test_db",
        "postgresql://127.0.0.1:5432/myrehab_integration_test",
    ],
)
def test_dedicated_test_dbs_are_allowed(url):
    assert _is_forbidden_test_db(url) is False


# ── staging and live targets (D-05 hardening) ────────────────────────────────


@pytest.mark.parametrize(
    "url",
    [
        # Staging holds real-shaped clinical data. A truncating harness must never
        # touch it — even if the DB name honestly contains "test".
        "postgresql://localhost:55432/uzcure_staging",
        "postgresql://localhost:5432/staging_test",
        "postgresql://staging-db.internal:5432/anything_test",
        "postgresql://localhost:5432/myrehab_production",
        "postgresql://localhost:5432/live_test",
        "postgresql://prod-pg.internal:5432/some_test",
    ],
)
def test_staging_and_live_targets_are_refused(url):
    assert _is_forbidden_test_db(url) is True


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://localhost:5432/myrehab_test",
        "postgresql://127.0.0.1:55432/uzcure_test",
    ],
)
def test_dedicated_test_databases_are_still_allowed(url):
    """The guard must not become so strict that legitimate CI targets fail."""
    assert _is_forbidden_test_db(url) is False


# ── defence in depth at the destructive call site ────────────────────────────


class _FakeEngine:
    def __init__(self, url):
        self.url = url


def test_drop_all_guard_refuses_production_engine():
    """The import-time check runs ONCE, far from drop_all. This assertion sits
    beside it, re-validating the engine's own URL at the moment of truth."""
    engine = _FakeEngine("postgresql://myrehab-pg.postgres.database.azure.com:5432/myrehab")
    with pytest.raises(RuntimeError, match="REFUSING a destructive schema operation"):
        assert_safe_destructive_target(engine)


def test_drop_all_guard_refuses_staging_engine():
    engine = _FakeEngine("postgresql://localhost:55432/uzcure_staging")
    with pytest.raises(RuntimeError, match="REFUSING"):
        assert_safe_destructive_target(engine)


def test_drop_all_guard_allows_dedicated_test_engine():
    assert_safe_destructive_target(_FakeEngine("postgresql://localhost:5432/myrehab_test")) is None


def test_drop_all_guard_allows_sqlite():
    """The fast suite runs on disposable SQLite; it must not be blocked."""
    assert_safe_destructive_target(_FakeEngine("sqlite:///:memory:")) is None


def test_drop_all_guard_does_not_leak_credentials_in_its_error():
    """The message names host/db only — never a password from the URL."""
    engine = _FakeEngine("postgresql://someuser:sup3rsecret@localhost:5432/myrehab")
    with pytest.raises(RuntimeError) as ei:
        assert_safe_destructive_target(engine)
    assert "sup3rsecret" not in str(ei.value)
    assert "someuser" not in str(ei.value)
