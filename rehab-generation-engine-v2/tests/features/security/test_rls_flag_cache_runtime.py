"""Actual PostgreSQL regressions for cold and expired tenant-flag caches."""
import os

import pytest
from sqlalchemy import event, text

from app.db.database import SessionLocal
from app.db.rls_session import (
    apply_rls_context_to_transaction, reset_current_clinic, reset_web_scope,
    set_current_clinic, set_web_scope,
)
from app.models.feature_flag import FeatureFlag
from app.services import feature_flags

pytestmark = [pytest.mark.integration, pytest.mark.skipif(
    'sqlite' in os.environ.get('DATABASE_URL', 'sqlite:///').lower(), reason='PostgreSQL RLS required',
)]


@pytest.fixture(autouse=True)
def flag_and_context(monkeypatch):
    monkeypatch.delenv('FEATURE_FLAG_RLS_TENANT_ISOLATION', raising=False)
    monkeypatch.setattr(feature_flags, '_flag_cache', {})
    clinic_token = set_current_clinic(None)
    web_token = set_web_scope(True)
    with SessionLocal() as db:
        db.add(FeatureFlag(name='rls_tenant_isolation', enabled=True, rollout_percentage=100))
        db.commit()
    yield
    reset_current_clinic(clinic_token)
    reset_web_scope(web_token)


@pytest.mark.parametrize('cache_state', ['cold', 'committed', 'rolled_back'])
def test_enabled_tenant_isolation_survives_cache_lifecycle(cache_state):
    if cache_state != 'cold':
        with SessionLocal() as db:
            feature_flags.refresh_flag_cache(db)
            db.commit() if cache_state == 'committed' else db.rollback()
    with SessionLocal() as db:
        # Authentication starts a transaction before tenant resolution.
        db.execute(text('SELECT 1'))
        set_current_clinic(7)
        apply_rls_context_to_transaction(db)
        assert db.execute(text("SELECT current_setting('app.clinic_id', true)")).scalar() == '7'
        db.commit()
        # The next transaction must retain enforcement without an ORM reload.
        assert db.execute(text("SELECT current_setting('app.clinic_id', true)")).scalar() == '7'


def test_cached_flag_remains_readable_after_source_session_rollback_and_close():
    with SessionLocal() as db:
        feature_flags.refresh_flag_cache(db)
        db.rollback()
    assert feature_flags.is_enabled('rls_tenant_isolation', clinic_id=7, db=None) is True


def test_tenant_transaction_bridge_propagates_scope_write_failure(monkeypatch):
    with SessionLocal() as db:
        feature_flags.refresh_flag_cache(db)
        db.commit()
        db.execute(text('SELECT 1'))
        set_current_clinic(7)
        def fail_scope(conn, cursor, statement, parameters, context, executemany):
            if "set_config('app.clinic_id'" in statement:
                raise RuntimeError('injected tenant scope write failure')
        event.listen(db.get_bind(), 'before_cursor_execute', fail_scope)
        try:
            with pytest.raises(RuntimeError, match='injected tenant scope'):
                apply_rls_context_to_transaction(db)
        finally:
            event.remove(db.get_bind(), 'before_cursor_execute', fail_scope)


def test_uncommitted_flag_changes_do_not_escape_to_other_requests():
    """Independent review hypothesis: a rolled-back update poisons the cache."""
    with SessionLocal() as writer:
        flag = writer.query(FeatureFlag).filter_by(name='rls_tenant_isolation').one()
        flag.enabled = False
        writer.flush()
        feature_flags.is_enabled('rls_tenant_isolation', clinic_id=7, db=writer)
        writer.rollback()
    with SessionLocal() as reader:
        assert feature_flags.is_enabled('rls_tenant_isolation', clinic_id=7, db=reader) is True


def test_an_empty_refresh_does_not_remove_scope_from_an_active_request():
    """Independent review hypothesis: cache replacement disables the next txn."""
    with SessionLocal() as request:
        set_current_clinic(7)
        apply_rls_context_to_transaction(request)
        assert request.execute(text("SELECT current_setting('app.clinic_id', true)")).scalar() == '7'
        request.commit()
        with SessionLocal() as flags_db:
            flags_db.query(FeatureFlag).delete()
            flags_db.commit()
            feature_flags.refresh_flag_cache(flags_db)
        assert request.execute(text("SELECT current_setting('app.clinic_id', true)")).scalar() == '7'
