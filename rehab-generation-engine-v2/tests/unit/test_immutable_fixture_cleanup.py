"""Fixture cleanup must never leave production identity guards disabled."""

from types import SimpleNamespace
import os
import re

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from tests.conftest import _pg_fixture_truncate


def test_cleanup_rejects_non_test_database_before_any_connection():
    with pytest.raises(RuntimeError, match="REFUSING"):
        _pg_fixture_truncate(SimpleNamespace(url="postgresql://invalid@localhost/uzcure_preview"), ["clinics"])


@pytest.fixture
def guarded_engine():
    from tests.conftest import PG_TEST_URL
    from app.db.database import engine

    if not PG_TEST_URL:
        pytest.skip("Requires the isolated migrated PostgreSQL release gate")
    with engine.connect() as conn:
        if conn.execute(text("SELECT to_regclass('public.managed_media_objects')")).scalar_one() is None:
            pytest.skip("Requires the native object migration")
    return engine


def assert_guard_is_active(engine):
    with engine.begin() as conn:
        assert conn.execute(text("""SELECT tgenabled FROM pg_trigger
            WHERE tgrelid='public.managed_media_objects'::regclass
            AND tgname='managed_media_no_truncate'""")).scalar_one() == "O"
        with pytest.raises(DBAPIError):
            with conn.begin_nested():
                conn.execute(text("TRUNCATE public.managed_media_objects"))


def test_cleanup_restores_immutable_guard_after_success(guarded_engine):
    _pg_fixture_truncate(guarded_engine, ["clinics"])
    assert_guard_is_active(guarded_engine)


def test_cleanup_failure_rolls_back_immutable_guard_suspension(guarded_engine):
    with pytest.raises(DBAPIError):
        _pg_fixture_truncate(guarded_engine, ["fixture_cleanup_missing_table"])
    assert_guard_is_active(guarded_engine)


def test_runtime_role_cannot_suspend_fixture_guard(guarded_engine):
    role = os.environ["SOURCE_PERMISSION_TEST_ROLE"]
    assert re.fullmatch(r"[a-z][a-z0-9_]*", role)
    restricted = create_engine(guarded_engine.url, connect_args={"options": f"-c role={role}"})
    try:
        with pytest.raises(RuntimeError, match="fixture-control"):
            _pg_fixture_truncate(restricted, ["clinics"])
    finally:
        restricted.dispose()
    assert_guard_is_active(guarded_engine)
