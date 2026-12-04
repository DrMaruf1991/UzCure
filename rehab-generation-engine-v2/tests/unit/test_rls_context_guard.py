from sqlalchemy.dialects.postgresql import dialect

from app.db.rls_context_guard import context_guard_sql


def test_guard_is_restrictive_and_role_scoped_for_reads_and_writes():
    sql = context_guard_sql("plan_generation_jobs", "myrehab_app", quote=dialect().identifier_preparer.quote)[1]
    assert "AS RESTRICTIVE FOR ALL TO myrehab_app" in sql
    assert "IS NOT NULL" in sql
    assert "WITH CHECK" in sql
    assert "myrehab_mobile_app" not in sql


def test_database_identifiers_are_quoted():
    sql = context_guard_sql('odd"table', 'odd"role', quote=dialect().identifier_preparer.quote)[1]
    assert '"odd""table"' in sql
    assert '"odd""role"' in sql


def test_api_context_enforcement_does_not_enable_shared_strict_policy(monkeypatch):
    from app.db import rls

    monkeypatch.setenv("API_DATABASE_CONTEXT_GUARD", "true")
    monkeypatch.delenv("FEATURE_FLAG_RLS_STRICT", raising=False)
    # The guard is API-only: the shared policies stay permissive, and the
    # runtime marks sessions for whichever policy is installed (DA-5, OM-33).
    assert rls.strict_rls_enabled() is False
