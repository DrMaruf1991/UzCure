"""Seeding a subset of roles must still commit a consistent graph.

Once a role can be omitted (no password supplied), every relational step that
joins two roles becomes conditional. The failure this guards is a KeyError on
`users["gp"]` — or a graph step silently run against a role that was never
created — when an operator supplies passwords for only some accounts.

The Postgres-backed graph test in tests/api/ is skipped outside the harness, so
this exercises the same selection logic against recording doubles.
"""

import importlib

import pytest

MOD = "app.seeds.seed_test_users"
ROLE_ENVS = [
    "SEED_TEST_USER_PASSWORD",
    "SEED_TEST_USER_PASSWORD_DOCTOR",
    "SEED_TEST_USER_PASSWORD_CLINIC_ADMIN",
    "SEED_TEST_USER_PASSWORD_NURSE",
    "SEED_TEST_USER_PASSWORD_PATIENT",
    "SEED_TEST_USER_PASSWORD_CAREGIVER",
    "SEED_TEST_USER_PASSWORD_GP",
    "SEED_TEST_USER_PASSWORD_ADMIN",
]


class _Row:
    def __init__(self, ident):
        self.id = ident


class _FakeSession:
    def __init__(self):
        self.committed = False
        self.rolled_back = False

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        pass


@pytest.fixture
def harness(monkeypatch):
    """Import the seeder with a clean environment and every DB call recorded."""
    for name in ROLE_ENVS:
        monkeypatch.delenv(name, raising=False)
    # ENVIRONMENT is left as the suite sets it; _enabled() only needs it to be
    # non-production, and overriding it here re-validates Settings and fails.
    monkeypatch.setenv("SEED_TEST_USERS", "true")

    seeds = importlib.import_module(MOD)
    session = _FakeSession()
    calls = {"users": [], "steps": []}

    monkeypatch.setattr(seeds, "SessionLocal", lambda: session)
    monkeypatch.setattr(seeds, "_get_or_create_default_clinic", lambda db: _Row(1))

    def _fake_upsert(db, label, phone, password, role):
        calls["users"].append(role)
        return _Row(100 + len(calls["users"]))

    monkeypatch.setattr(seeds, "_upsert_user", _fake_upsert)

    for step in (
        "_ensure_doctor_profile",
        "_ensure_membership",
        "_ensure_patient",
        "_ensure_doctor_patient",
        "_ensure_caregiver_link",
        "_ensure_nurse_visit",
        "_ensure_gp_territorial_access",
    ):
        def _record(*_a, _step=step, **_kw):
            calls["steps"].append(_step)
            return _Row(7)

        monkeypatch.setattr(seeds, step, _record)

    return seeds, session, calls


def test_only_roles_with_a_password_are_created(monkeypatch, harness):
    seeds, session, calls = harness
    monkeypatch.setenv("SEED_TEST_USER_PASSWORD_DOCTOR", "d-pw")
    monkeypatch.setenv("SEED_TEST_USER_PASSWORD_PATIENT", "p-pw")

    seeds.seed()

    assert sorted(calls["users"]) == ["doctor", "patient"]
    assert session.committed is True


def test_missing_gp_does_not_raise_and_skips_its_step(monkeypatch, harness):
    """THE regression: users['gp'] used to be indexed unconditionally."""
    seeds, session, calls = harness
    monkeypatch.setenv("SEED_TEST_USER_PASSWORD", "shared-pw")
    monkeypatch.delenv("SEED_TEST_USER_PASSWORD_GP", raising=False)
    monkeypatch.setattr(seeds, "NO_SHARED_PASSWORD_ROLES", frozenset({"admin", "gp"}))

    seeds.seed()

    assert "gp" not in calls["users"]
    assert "_ensure_gp_territorial_access" not in calls["steps"]
    assert session.rolled_back is False, "a skipped role must not fail the seed"
    assert session.committed is True


def test_without_a_patient_no_patient_scoped_step_runs(monkeypatch, harness):
    """Caregiver link, nurse visit and doctor assignment all hang off the
    patient; none may run when the patient was not seeded."""
    seeds, session, calls = harness
    monkeypatch.setenv("SEED_TEST_USER_PASSWORD_DOCTOR", "d-pw")
    monkeypatch.setenv("SEED_TEST_USER_PASSWORD_CAREGIVER", "c-pw")
    monkeypatch.setenv("SEED_TEST_USER_PASSWORD_NURSE", "n-pw")

    seeds.seed()

    for step in (
        "_ensure_patient",
        "_ensure_doctor_patient",
        "_ensure_caregiver_link",
        "_ensure_nurse_visit",
    ):
        assert step not in calls["steps"], f"{step} ran without a seeded patient"
    assert "_ensure_doctor_profile" in calls["steps"], "doctor-only setup should still run"
    assert session.committed is True


def test_the_five_qa_roles_build_their_full_graph(monkeypatch, harness):
    """The configuration this change exists to support: five roles, no admin."""
    seeds, session, calls = harness
    for role in ("doctor", "clinic_admin", "nurse", "patient", "caregiver"):
        monkeypatch.setenv(f"SEED_TEST_USER_PASSWORD_{role.upper()}", f"{role}-pw")

    seeds.seed()

    assert sorted(calls["users"]) == [
        "caregiver",
        "clinic_admin",
        "doctor",
        "nurse",
        "patient",
    ]
    assert "admin" not in calls["users"], "the super-admin must stay out"
    for step in (
        "_ensure_doctor_profile",
        "_ensure_patient",
        "_ensure_doctor_patient",
        "_ensure_caregiver_link",
        "_ensure_nurse_visit",
    ):
        assert step in calls["steps"], f"{step} did not run for the five-role set"
    assert session.committed is True
