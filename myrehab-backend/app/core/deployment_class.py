"""What kind of deployment this process is, as one explicit setting.

Root (owner, 2026-10-09: staging must "work like in production"). Every
"is this a real deployment?" decision read the ENVIRONMENT label, and staging
runs ENVIRONMENT=development (fixture_provider.py, measured on
myrehab-staging-api-1 2026-10-09), so staging silently took the development
branch of each gate: loopback credentialed CORS, unsigned clinical policy,
fixture modes, SQLite, the encryption-key fallback, the OTP bypass, no rate
limit, no LLM preflight. One label was carrying two meanings: which
configuration/secrets set to load, and how strictly to behave.

DEPLOYMENT_CLASS separates the second meaning: local | test | staging |
production. staging and production are REAL deployments and every gate treats
them identically. Unset, `real_deployment()` answers None and each gate keeps
its previous ENVIRONMENT rule unchanged, so nothing changes silently until a
host declares its class. An unknown value raises: it cannot be told apart from
production by the checks that read it.

This file is shipped identically by the engine and the host (the engine
overlays the host); keep both copies byte-identical.
"""

from __future__ import annotations

import os

DEPLOYMENT_CLASSES = ("local", "test", "staging", "production")
REAL_DEPLOYMENT_CLASSES = frozenset({"staging", "production"})


class UnknownDeploymentClass(ValueError):
    pass


def validate_deployment_class(value: str | None) -> str:
    """'' (unset) or one of DEPLOYMENT_CLASSES, exact and lower case."""
    text = (value or "").strip()
    if text and text not in DEPLOYMENT_CLASSES:
        raise UnknownDeploymentClass(
            f"DEPLOYMENT_CLASS={value!r} is not one of {list(DEPLOYMENT_CLASSES)} (exact, lower case)."
        )
    return text


def deployment_class(value: str | None = None) -> str | None:
    """The declared class, or None when DEPLOYMENT_CLASS is unset."""
    raw = os.environ.get("DEPLOYMENT_CLASS") if value is None else value
    return validate_deployment_class(raw) or None


def real_deployment(value: str | None = None) -> bool | None:
    """True for staging/production, False for local/test, None when undeclared
    (the caller then applies its previous ENVIRONMENT rule)."""
    declared = deployment_class(value)
    return None if declared is None else declared in REAL_DEPLOYMENT_CLASSES
