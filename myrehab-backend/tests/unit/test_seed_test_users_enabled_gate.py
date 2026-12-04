"""Fail-closed gate for known-password test-account seeding.

Security finding (2026-07-21): the six fixed-phone, known-password accounts
(doctor/clinic-admin/nurse/patient/caregiver/system-admin) were confirmed
loginable on the live production API. `SEED_TEST_USERS=false` is set in prod, but
`_enabled()` previously DEFAULTED ON — so a lost/blank env var would silently
re-seed those accounts (including a platform admin) on the next deploy.

These hermetic tests (no DB) pin the fail-closed contract: in production, seeding
requires EXPLICIT opt-in; a missing var must NOT seed.
"""

import importlib

import pytest

seed_mod = importlib.import_module("app.seeds.seed_test_users")


# S1 (2026-10-11): decided by the declared DEPLOYMENT_CLASS, never the ENVIRONMENT label
# (staging runs ENVIRONMENT=development). Production never seeds known-password accounts,
# not even on opt-in; staging seeds them only on the explicit opt-in; local/test default on.
@pytest.mark.parametrize(
    "klass, seed_var, expected",
    [
        ("production", None, False),
        ("production", "", False),
        ("production", "false", False),
        ("production", "true", False),
        ("production", "1", False),
        ("staging", None, False),
        ("staging", "false", False),
        ("staging", "true", True),
        ("staging", "on", True),
        ("local", None, True),
        ("local", "false", False),
        ("test", None, True),
    ],
)
@pytest.mark.parametrize("label", ["production", "development", None])
def test_enabled_follows_the_class_never_the_label(monkeypatch, klass, seed_var, expected, label):
    monkeypatch.setenv("DEPLOYMENT_CLASS", klass)
    if label is None:
        monkeypatch.delenv("ENVIRONMENT", raising=False)
    else:
        monkeypatch.setenv("ENVIRONMENT", label)
    if seed_var is None:
        monkeypatch.delenv("SEED_TEST_USERS", raising=False)
    else:
        monkeypatch.setenv("SEED_TEST_USERS", seed_var)

    assert seed_mod._enabled() is expected


def test_production_missing_var_does_not_seed(monkeypatch):
    """The exact footgun: prod with SEED_TEST_USERS lost must NOT seed."""
    monkeypatch.setenv("DEPLOYMENT_CLASS", "production")
    monkeypatch.delenv("SEED_TEST_USERS", raising=False)
    assert seed_mod._enabled() is False


def test_an_undeclared_class_never_seeds(monkeypatch):
    monkeypatch.delenv("DEPLOYMENT_CLASS", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("SEED_TEST_USERS", "true")
    assert seed_mod._enabled() is False
