"""Distinct secrets must be distinct values (RC-39).

REPRODUCED ON THE LIVE DEPLOYED SYSTEM, 2026-08-31: production ran with
CSRF_SECRET and MYREHAB_SIGNING_KEY_V1 holding the SAME 64-hex value (both
hashed to 340b1c9d9792 in Key Vault). Nothing in the codebase objected: every
existing validator is a `@field_validator`, which by construction can only see
one field and therefore cannot see a collision between two.

Why it matters, concretely. One value covered two trust domains:

  * CSRF_SECRET signs the `mr_csrf` double-submit cookie, a value that is
    deliberately readable by JavaScript (auth_cookies.py:127 forces
    httponly=False) and echoed on every mutating request.
  * MYREHAB_SIGNING_KEY_V1 signs the tamper-evident evidence ledger
    (ledger_writer.py:130), the record that attests a clinical plan was not
    altered after the fact.

So the key underwriting clinical audit integrity was the same key handed to the
browser's JS context. Any disclosure of the CSRF secret would also let an
attacker mint ledger signatures. The blast radius of the weaker secret became
the blast radius of the strongest one.

The rotation fixed that instance. This test fixes the CLASS: the collision is
now refused at startup, for every pair of key material, so it cannot recur
through a copy-pasted .env or a re-used Key Vault value.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError


def _make_settings(**overrides):
    from app.core.config import Settings

    base = {
        "SECRET_KEY": "a" * 32,
        "DATABASE_URL": "postgresql://x:x@localhost/x",
        "ENCRYPTION_KEY_V1": "I1481cUgUuhB3wWew0a8edZ3SfGXNcpZDhcZPj_ir18=",
        "BLIND_INDEX_KEY_V1": "sUsCoDPYM7DguGCD4YwuwdxuUH8kryZx2hknOY70XcY=",
        "MYREHAB_SIGNING_KEY_V1": "signing-key-" + "x" * 32,
        "CRON_SECRET": "cron-secret-" + "x" * 16,
        "ANTHROPIC_API_KEY": "sk-ant-test-placeholder",
    }
    base.update(overrides)
    with pytest.MonkeyPatch.context() as mp:
        for k, v in base.items():
            mp.setenv(k, str(v))
        return Settings()


# ── the exact production defect ──────────────────────────────────────────────

def test_csrf_secret_must_not_equal_the_ledger_signing_key() -> None:
    """The precise configuration production was running on 2026-08-31."""
    shared = "d" * 64
    with pytest.raises(ValidationError) as exc:
        _make_settings(CSRF_SECRET=shared, MYREHAB_SIGNING_KEY_V1=shared)

    message = str(exc.value)
    assert "CSRF_SECRET" in message
    assert "MYREHAB_SIGNING_KEY_V1" in message


def test_the_error_tells_the_operator_what_to_do() -> None:
    """A refusal to boot that does not say how to fix it just gets reverted."""
    shared = "d" * 64
    with pytest.raises(ValidationError) as exc:
        _make_settings(CSRF_SECRET=shared, MYREHAB_SIGNING_KEY_V1=shared)

    message = str(exc.value)
    assert "openssl rand -hex 32" in message
    # The message must never quote the offending secret itself.
    assert shared not in message


# ── the whole class, not just the one pair ───────────────────────────────────

@pytest.mark.parametrize(
    "field_a,field_b",
    [
        ("SECRET_KEY", "CSRF_SECRET"),
        ("SECRET_KEY", "MYREHAB_SIGNING_KEY_V1"),
        ("CRON_SECRET", "CSRF_SECRET"),
        ("CRON_SECRET", "MYREHAB_SIGNING_KEY_V1"),
        ("MYREHAB_SIGNING_KEY_V1", "MYREHAB_SIGNING_KEY_V2"),
    ],
)
def test_no_two_pieces_of_key_material_may_share_a_value(field_a, field_b) -> None:
    shared = "e" * 64
    with pytest.raises(ValidationError) as exc:
        _make_settings(**{field_a: shared, field_b: shared})
    assert field_a in str(exc.value) and field_b in str(exc.value)


# ── the guard must not fire on legitimate configurations ─────────────────────

def test_distinct_values_boot_normally() -> None:
    """The live production configuration after rotation must still start."""
    settings = _make_settings(
        CSRF_SECRET="c" * 64,
        MYREHAB_SIGNING_KEY_V1="s" * 64,
    )
    assert settings.CSRF_SECRET != settings.MYREHAB_SIGNING_KEY_V1


def test_unset_optional_secrets_are_not_a_collision() -> None:
    """CSRF_SECRET and MYREHAB_SIGNING_KEY_V2 both default to "".

    Comparing them naively would make every default deployment refuse to boot —
    a far worse outage than the defect being fixed. Empty means "not set", and
    two unset values are not a shared secret.
    """
    settings = _make_settings(CSRF_SECRET="", MYREHAB_SIGNING_KEY_V2="")
    assert settings.CSRF_SECRET == ""
    assert settings.MYREHAB_SIGNING_KEY_V2 == ""


def test_the_guard_applies_outside_production_too() -> None:
    """A collision is a defect in every environment.

    Staging shares this Key Vault; catching it only in production means the
    mistake is found last, in the place it costs most.
    """
    shared = "f" * 64
    for environment in ("development", "staging", "test"):
        with pytest.raises(ValidationError):
            _make_settings(
                ENVIRONMENT=environment,
                CSRF_SECRET=shared,
                MYREHAB_SIGNING_KEY_V1=shared,
            )
