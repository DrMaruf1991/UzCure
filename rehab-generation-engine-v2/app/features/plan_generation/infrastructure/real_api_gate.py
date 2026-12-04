"""REAL_API_GATE — no paid provider request unless it is deliberate (owner's zero-waste rule, 2026-10-04).

A real request to a model provider is allowed only:
  * in a real deployment (DEPLOYMENT_CLASS staging or production; S1/ENV-1), or
  * when REAL_API_GATE=on AND the request is declared with REAL_API_PURPOSE, REAL_API_RUN_ID,
    REAL_API_EXPECTED and REAL_API_WHY_NOT_OFFLINE (why recorded/replayed responses cannot prove it).

Inside pytest the gate defers to the socket-level network guard (tests/conftest.py): a test's provider
client is its own double and never touches the network, and any real outbound connection is refused there
and fails the test, whichever SDK made it. Development and debugging use the fixture/replay providers and
recorded responses instead.
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)

_DECLARATION = ("REAL_API_PURPOSE", "REAL_API_RUN_ID", "REAL_API_EXPECTED", "REAL_API_WHY_NOT_OFFLINE")


def _deployed() -> bool:
    """A real deployment: DEPLOYMENT_CLASS staging/production (undeclared counts as real)."""
    from app.core.deployment_class import real_deployment

    return real_deployment()


class RealApiGateClosed(RuntimeError):
    """A real provider request was attempted where the gate forbids it.

    `reason` is a code (`gate_off`, `undeclared`) an operator alert may carry;
    the message is for a log line."""

    def __init__(self, message: str, *, reason: str = "closed"):
        super().__init__(message)
        self.reason = reason


def closed_reason() -> str | None:
    """Why a real provider request may not be made here, or None when it may.

    The one answer every paid request obeys (generation calls through `check`, and the registry
    embedding maintenance, which must not keep a second, narrower rule of its own): a deployed
    environment, or a declared REAL_API_GATE. Unlike `check` it does not defer to pytest.
    """
    if _deployed():
        return None
    if (os.environ.get("REAL_API_GATE") or "off").strip().lower() != "on":
        return "gate_off"
    if any(not (os.environ.get(name) or "").strip() for name in _DECLARATION):
        return "undeclared"
    return None


def check(provider: str, stage: str | None = None) -> None:
    from app.features.plan_generation.application import call_ledger
    from . import engineering_spend_budget as engineering
    # Real evaluation/maintenance work needs an explicit shared authorization,
    # even on staging. Pytest's offline doubles remain under its network guard.
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        ctx = call_ledger.current()
        embedding = call_ledger.embedding_ledger()
        declared = (os.environ.get("REAL_API_GATE") or "").strip().lower() == "on"
        if call_ledger.is_evaluation(ctx) or (embedding and embedding["job_id"] is None) or declared:
            engineering.require_engineering_configuration()
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    if _deployed():
        return
    if (os.environ.get("REAL_API_GATE") or "off").strip().lower() != "on":
        raise RealApiGateClosed(
            f"REAL_API_GATE is off: real {provider} requests are disabled outside staging/production",
            reason="gate_off",
        )
    missing = [name for name in _DECLARATION if not (os.environ.get(name) or "").strip()]
    if missing:
        raise RealApiGateClosed(
            f"REAL_API_GATE is on but the request is undeclared: missing {', '.join(missing)}",
            reason="undeclared",
        )
    logger.warning(
        "real_api_request provider=%s stage=%s purpose=%s run_id=%s",
        provider, stage or "-", os.environ["REAL_API_PURPOSE"], os.environ["REAL_API_RUN_ID"],
    )


def boot_refusal() -> str | None:
    """Why this process must not start, or None.

    A declared gate (REAL_API_GATE=on) makes EVERY paid request reserve against
    the shared engineering spend guard (`check`, engineering_spend_budget).
    Without a usable guard each generation call raised EngineeringSpendRefused,
    a GenerationSpendCapReached, so a doctor read "budget exhausted" at the
    first generation while /health stayed green. That was staging on
    2026-10-09: REAL_API_GATE=on, no ENGINEERING_SPEND_*. The configuration
    contradicts itself, so the process refuses to start instead, as start.sh
    already does for a stop budget shorter than the drain.

    No provider is contacted; the ledger is opened read-write, never created.
    """
    if (os.environ.get("REAL_API_GATE") or "off").strip().lower() != "on":
        return None
    from . import engineering_spend_budget as engineering

    try:
        config = engineering.configuration()
        if config is None:
            return (
                "REAL_API_GATE=on makes every paid request reserve against the shared engineering "
                "spend guard, but ENGINEERING_SPEND_LEDGER and ENGINEERING_SPEND_SCOPE are not set"
            )
        state = engineering.status(*config)
    except Exception as exc:  # noqa: BLE001 - any unusable guard refuses the boot
        return f"the shared engineering spend guard is unusable: {type(exc).__name__}: {exc}"
    if not state.get("coverage_verified"):
        return (
            "the shared engineering spend guard has no verified opening coverage; every paid "
            "request would be refused (engineering_spend_budget verify-opening)"
        )
    return None


if __name__ == "__main__":
    import sys

    refusal = boot_refusal()
    if refusal:
        print(f"FATAL: {refusal}. No generation could be paid for; refusing to start.", file=sys.stderr)
        sys.exit(1)
