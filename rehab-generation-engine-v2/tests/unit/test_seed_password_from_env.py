"""The seeded QA accounts must not carry a password committed to the repository.

WHAT WAS WRONG. `TEST_USERS` held six string literals that were real, working
passwords for accounts on the live API — including a platform admin. A password
in source control is disclosed to everyone who has ever had read access, is
present in every clone, and cannot be un-disclosed by editing the file.

WHAT CHANGED. The password now comes from SEED_TEST_USER_PASSWORD at run time,
with no default and no fallback. If seeding is enabled without it, the seeder
SKIPS and logs an error: inventing a password creates accounts nobody can sign
into, and any built-in default would simply be a committed credential again.
"""

import importlib
import re
from pathlib import Path

import pytest

MOD = "app.seeds.seed_test_users"


@pytest.fixture
def seeds(monkeypatch):
    monkeypatch.delenv("SEED_TEST_USER_PASSWORD", raising=False)
    return importlib.import_module(MOD)


# ── the regression ──────────────────────────────────────────────────────────


def test_test_users_carries_no_password(seeds):
    """THE regression. Each entry is (label, phone, role) — three fields. A
    fourth would mean a credential is back in the tuple."""
    assert seeds.TEST_USERS, "the seed list must not be empty"
    for entry in seeds.TEST_USERS:
        assert len(entry) == 3, (
            f"{entry[0]}: expected (label, phone, role), got {len(entry)} fields"
        )


def test_module_source_contains_no_password_literal():
    """Belt and braces: catches a literal reintroduced anywhere in the file, not
    just inside TEST_USERS."""
    src = Path(importlib.import_module(MOD).__file__).read_text(encoding="utf-8")
    # The shape that was committed: a capitalised word followed by 1991@
    assert not re.search(r"[A-Z][a-z]+1991@", src), "a password literal is back in the seeder"


def test_still_seeds_all_seven_roles(seeds):
    roles = sorted(role for (_label, _phone, role) in seeds.TEST_USERS)
    assert roles == ["admin", "caregiver", "clinic_admin", "doctor", "gp", "nurse", "patient"]


@pytest.mark.parametrize("value", ["true", "1", "yes", "on", "TRUE"])
def test_gp_only_demo_requires_explicit_enable(monkeypatch, seeds, value):
    monkeypatch.setenv(seeds.GP_DEMO_ENABLED_ENV, value)
    assert seeds._gp_demo_enabled() is True


@pytest.mark.parametrize("value", ["", "false", "0", "no", "off"])
def test_gp_only_demo_is_fail_closed_when_not_explicitly_enabled(monkeypatch, seeds, value):
    monkeypatch.setenv(seeds.GP_DEMO_ENABLED_ENV, value)
    assert seeds._gp_demo_enabled() is False


# ── the environment gate ────────────────────────────────────────────────────


def test_password_is_none_when_unset(seeds):
    assert seeds._seed_password() is None


@pytest.mark.parametrize("blank", ["", "   ", "\t"])
def test_blank_password_is_treated_as_unset(monkeypatch, seeds, blank):
    """A blank var is an operator mistake, not an instruction to use an empty
    password."""
    monkeypatch.setenv("SEED_TEST_USER_PASSWORD", blank)
    assert seeds._seed_password() is None


def test_password_is_read_and_trimmed(monkeypatch, seeds):
    monkeypatch.setenv("SEED_TEST_USER_PASSWORD", "  s3cret-from-vault  ")
    assert seeds._seed_password() == "s3cret-from-vault"


def test_seed_skips_and_logs_when_enabled_without_a_password(monkeypatch, seeds, caplog):
    """Fail CLOSED: enabled but unconfigured must not silently create accounts,
    and must not proceed to touch the database."""
    monkeypatch.setenv("SEED_TEST_USERS", "true")
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.delenv("SEED_TEST_USER_PASSWORD", raising=False)

    called = {"db": False}

    def _boom():
        called["db"] = True
        raise AssertionError("seed() opened a DB session without a password")

    monkeypatch.setattr(seeds, "SessionLocal", _boom)
    with caplog.at_level("ERROR"):
        seeds.seed()

    assert called["db"] is False
    messages = " ".join(r.getMessage() for r in caplog.records)
    assert "SEED_TEST_USER_PASSWORD" in messages, (
        "the operator must be told which variable is missing"
    )


def test_disabled_seeder_does_not_require_a_password(monkeypatch, seeds):
    """The password gate must sit AFTER the enabled check, so a correctly
    disabled seeder stays silent rather than complaining about config it does
    not need."""
    monkeypatch.setenv("SEED_TEST_USERS", "false")
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setattr(
        seeds, "SessionLocal", lambda: (_ for _ in ()).throw(AssertionError("must not open a DB"))
    )
    seeds.seed()  # must simply return


# ── per-role passwords and the admin carve-out ──────────────────────────────


def test_per_role_password_overrides_the_shared_one(monkeypatch, seeds):
    monkeypatch.setenv("SEED_TEST_USER_PASSWORD", "shared-pw")
    monkeypatch.setenv("SEED_TEST_USER_PASSWORD_DOCTOR", "  doctor-pw  ")
    assert seeds._password_for("doctor") == "doctor-pw"
    assert seeds._password_for("nurse") == "shared-pw"


def test_admin_never_inherits_the_shared_password(monkeypatch, seeds):
    """THE carve-out. A platform super-admin must not appear merely because an
    operator set one convenience variable for the QA accounts."""
    monkeypatch.setenv("SEED_TEST_USER_PASSWORD", "shared-pw")
    monkeypatch.delenv("SEED_TEST_USER_PASSWORD_ADMIN", raising=False)
    assert seeds._password_for("admin") is None


def test_admin_seeds_only_on_its_own_explicit_variable(monkeypatch, seeds):
    monkeypatch.delenv("SEED_TEST_USER_PASSWORD", raising=False)
    monkeypatch.setenv("SEED_TEST_USER_PASSWORD_ADMIN", "deliberate-admin-pw")
    assert seeds._password_for("admin") == "deliberate-admin-pw"


@pytest.mark.parametrize("blank", ["", "   ", "\t"])
def test_blank_per_role_password_falls_back_not_seeds_empty(monkeypatch, seeds, blank):
    monkeypatch.setenv("SEED_TEST_USER_PASSWORD", "shared-pw")
    monkeypatch.setenv("SEED_TEST_USER_PASSWORD_DOCTOR", blank)
    assert seeds._password_for("doctor") == "shared-pw"

    monkeypatch.setenv("SEED_TEST_USER_PASSWORD_ADMIN", blank)
    assert seeds._password_for("admin") is None, "a blank var must not seed the super-admin"


def test_role_env_name_matches_the_role(seeds):
    assert seeds._role_password_env("clinic_admin") == "SEED_TEST_USER_PASSWORD_CLINIC_ADMIN"


def test_seed_skips_when_only_unresolvable_roles_remain(monkeypatch, seeds, caplog):
    """Enabled, but every role's password is missing -> must not touch the DB."""
    monkeypatch.setenv("SEED_TEST_USERS", "true")
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.delenv("SEED_TEST_USER_PASSWORD", raising=False)
    for (_label, _phone, role) in seeds.TEST_USERS:
        monkeypatch.delenv(seeds._role_password_env(role), raising=False)

    monkeypatch.setattr(
        seeds, "SessionLocal", lambda: (_ for _ in ()).throw(AssertionError("must not open a DB"))
    )
    with caplog.at_level("ERROR"):
        seeds.seed()
    assert "SEED_TEST_USER_PASSWORD" in " ".join(r.getMessage() for r in caplog.records)
