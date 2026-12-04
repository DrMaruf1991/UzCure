"""destructive_guard must key on the DATABASE TARGET, not only ENVIRONMENT.

Regression for the live 2026-09-01 finding: the staging slot runs with
ENVIRONMENT=staging while sharing the production DATABASE_URL, so an
environment-only guard let "safe on staging" destructive scripts commit
against production clinical data.
"""
import pytest

from app.core import destructive_guard as dg


def test_refuses_when_db_host_is_production_even_in_staging(monkeypatch):
    monkeypatch.setattr(dg, "current_environment", lambda: "staging")
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://u:<password>@myrehab-pg.postgres.database.azure.com:5432/myrehab",
    )
    monkeypatch.setattr(dg, "targets_production_database", dg.targets_production_database)
    # force the env-var fallback path (config may be unavailable in tests)
    monkeypatch.setattr(dg, "get_settings", None, raising=False)
    with pytest.raises(dg.ProductionDestructiveOperationRefused):
        dg.guard_destructive_apply(apply=True, script_name="unit-test")


def test_allows_apply_against_non_production_db(monkeypatch):
    monkeypatch.setattr(dg, "current_environment", lambda: "staging")
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost:5432/dev")
    dg.guard_destructive_apply(apply=True, script_name="unit-test")


def test_dry_run_always_allowed_even_on_production(monkeypatch):
    monkeypatch.setattr(dg, "current_environment", lambda: "production")
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://u:<password>@myrehab-pg.postgres.database.azure.com:5432/myrehab",
    )
    dg.guard_destructive_apply(apply=False, script_name="unit-test")


def test_override_flag_still_works(monkeypatch):
    monkeypatch.setattr(dg, "current_environment", lambda: "staging")
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://u:<password>@myrehab-pg.postgres.database.azure.com:5432/myrehab",
    )
    dg.guard_destructive_apply(apply=True, script_name="unit-test", override=True)


def test_refuses_apply_when_target_is_unresolvable(monkeypatch):
    """Adversarial review: unknown target + non-production env must fail
    CLOSED, not fall through to allow."""
    monkeypatch.setattr(dg, "current_environment", lambda: "staging")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(dg, "_effective_database_url", lambda: "")
    with pytest.raises(dg.ProductionDestructiveOperationRefused):
        dg.guard_destructive_apply(apply=True, script_name="unit-test")
