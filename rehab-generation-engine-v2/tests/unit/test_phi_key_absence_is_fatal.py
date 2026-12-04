"""A missing or invalid PHI key never yields a throwaway key outside tests (DA-8, E5-2).

Before: with ENVIRONMENT=development a missing ENCRYPTION_KEY_V1 (or the variable
spelled in another letter case, which Linux treats as a different name) made
FieldEncryption generate a RANDOM key. Every row written in that process was
unreadable after a restart, and migrations v1004/v1058/v1060 call the live
get_encryptor(), so they would have re-encrypted existing medication, allergy,
lab, consent and diagnosis PHI under a key that no longer exists.
"""

from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from app.core import encryption
from app.core.encryption import FieldEncryption


@pytest.fixture
def no_key(monkeypatch):
    monkeypatch.delenv("ENCRYPTION_KEY_V1", raising=False)
    monkeypatch.delenv("ENCRYPTION_KEY_V2", raising=False)
    return monkeypatch


# S1/ENV-1: "outside tests" is the declared DEPLOYMENT_CLASS, never the label;
# None is a process that declares no class (it is treated as real). The label is
# held at "development", the value staging runs, to show it changes nothing.
@pytest.mark.parametrize("declared", ["local", "staging", "production", None])
def test_a_missing_key_is_fatal_outside_tests(no_key, declared):
    no_key.setenv("ENVIRONMENT", "development")
    if declared is None:
        no_key.delenv("DEPLOYMENT_CLASS", raising=False)
    else:
        no_key.setenv("DEPLOYMENT_CLASS", declared)
    with pytest.raises(ValueError, match="ENCRYPTION_KEY_V1"):
        FieldEncryption()


@pytest.mark.skipif(
    __import__("os").name == "nt", reason="Windows environment names are case-insensitive"
)
def test_a_miscased_variable_is_fatal_and_named(no_key):
    no_key.setenv("ENVIRONMENT", "development")
    no_key.setenv("DEPLOYMENT_CLASS", "local")
    no_key.setenv("encryption_key_v1", Fernet.generate_key().decode())
    with pytest.raises(ValueError, match="ENCRYPTION_KEY_V1"):
        FieldEncryption()


@pytest.mark.parametrize("env", ["development", "staging"])
def test_an_invalid_key_is_fatal_outside_tests(no_key, env):
    no_key.setenv("ENVIRONMENT", env)
    no_key.setenv("DEPLOYMENT_CLASS", {"development": "local"}.get(env, env))
    no_key.setenv("ENCRYPTION_KEY_V1", "not-a-fernet-key")
    with pytest.raises(ValueError, match="ENCRYPTION_KEY_V1"):
        FieldEncryption()


def test_an_invalid_rotation_key_is_fatal_outside_tests(no_key):
    no_key.setenv("ENVIRONMENT", "development")
    no_key.setenv("DEPLOYMENT_CLASS", "local")
    no_key.setenv("ENCRYPTION_KEY_V1", Fernet.generate_key().decode())
    no_key.setenv("ENCRYPTION_KEY_V2", "not-a-fernet-key")
    with pytest.raises(ValueError, match="ENCRYPTION_KEY_V2"):
        FieldEncryption()


def test_tests_may_run_on_an_ephemeral_key_and_it_says_so(no_key):
    no_key.setenv("ENVIRONMENT", "test")
    enc = FieldEncryption()
    assert enc.ephemeral is True
    assert enc.decrypt(enc.encrypt("x")) == "x"


def test_migrations_refuse_to_run_without_a_durable_key(no_key):
    """alembic/env.py calls this before any revision runs, so no data migration
    can ever encrypt existing PHI under a generated key, whatever ENVIRONMENT says."""
    no_key.setenv("ENVIRONMENT", "test")
    with pytest.raises(RuntimeError, match="ENCRYPTION_KEY_V1"):
        encryption.require_durable_encryption_key()
    no_key.setenv("ENCRYPTION_KEY_V1", Fernet.generate_key().decode())
    encryption.require_durable_encryption_key()


def test_alembic_env_checks_the_key_before_migrating():
    import pathlib

    src = pathlib.Path(__file__).resolve().parents[2].joinpath("alembic", "env.py").read_text(encoding="utf-8")
    assert "require_durable_encryption_key()" in src
