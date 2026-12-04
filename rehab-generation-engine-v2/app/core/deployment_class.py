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
them identically. An unknown value raises: it cannot be told apart from
production by the checks that read it.

ONE DECISION, NO LABEL FALLBACK (ROOT S1/ENV-1, 2026-10-11). `real_deployment()`
used to answer None when the class was unset, and every gate then fell back to
its own reading of ENVIRONMENT. Staging never declared a class and runs
ENVIRONMENT=development (staging-probes/S1-engine/before.txt), so db87bbb and
04446a5 guarded nothing: the unsigned draft policy, the skipped LLM preflight,
credentialed localhost CORS, unkeyed legacy signatures and the fixture
affordances all stayed open. Now `real_deployment()` is a bool: an undeclared
class is treated as REAL (fail closed, the strictest behaviour), and
`Settings` refuses to start a process that does not declare one
(`require_declared_deployment_class`). Only local and test are not real.
ENVIRONMENT selects configuration; it gates nothing
(tests/architecture/test_no_environment_label_gates.py).

This file is shipped identically by the engine and the host (the engine
overlays the host); keep both copies byte-identical.
"""

from __future__ import annotations

import os

DEPLOYMENT_CLASSES = ("local", "test", "staging", "production")
REAL_DEPLOYMENT_CLASSES = frozenset({"staging", "production"})


class UnknownDeploymentClass(ValueError):
    pass


class UndeclaredDeploymentClass(ValueError):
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


def require_declared_deployment_class(value: str | None) -> str:
    """The declared class; an unset one refuses (a process must say what it is)."""
    declared = validate_deployment_class(value)
    if not declared:
        raise UndeclaredDeploymentClass(
            "DEPLOYMENT_CLASS is not set. Every process declares what it is: "
            f"one of {list(DEPLOYMENT_CLASSES)} (staging/production are real deployments; "
            "local for a developer machine, test for the test harness)."
        )
    return declared


def real_deployment(value: str | None = None) -> bool:
    """True for staging/production AND for an undeclared class (fail closed);
    False only for a declared local or test process. The one answer every
    "is this a real deployment?" gate obeys."""
    declared = deployment_class(value)
    return declared is None or declared in REAL_DEPLOYMENT_CLASSES
