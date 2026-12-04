"""Leg-level backoff for transient provider rate limits.

WHY THIS EXISTS
---------------
A provider 429 is transient by definition: the same request succeeds moments
later. Before this wrapper the chain treated it as terminal. Live evidence,
job ``6acd045c`` (RU leg of the v1.1 four-language acceptance run):

    error_code   PROVIDER_RATE_LIMIT
    detail       LLMUpstreamError: No configured generation provider is
                 currently available. <- ClientError: 429 RESOURCE_EXHAUSTED
    attempt_count 1
    tokens        119008 in / 47200 out
    stages        9 completed (complexity_profile ... claim_grounding_correction)

Nine completed stages and 166k billed tokens were discarded because one late
stage call hit a per-minute cap, with NO retry at any level. The English leg of
the same run, minutes earlier, completed against the same providers.

The retry lives here, wrapped around ONE leaf (``llm_factory._accounted_leaf``)
— never around the whole chain. C2 (P1-T6) moved it there deliberately: a 429
is provider-local capacity, not the provider being down, so it is repaired on
the same leg after its Retry-After, not by replaying every provider from the
primary. Wrapping the chain instead would multiply attempts across legs and
turn a rate limit into a retry storm, which is the failure this wrapper exists
to avoid, not cause.

Only rate limits are retried. A 5xx, an auth failure, an invalid request, or an
exhausted account are NOT retried here: a provider that is down fails over to
the next leg instead (``fallback_provider.py``), and retrying a hard rejection
burns quota to reproduce the same answer.

Every wait is logged. A retry that no one can see is a silent fallback, and a
generation that quietly took three minutes longer than it appears to have taken
is not diagnosable from the job row.
"""

from __future__ import annotations

import asyncio
import logging
import os
import random
import time
from typing import Any

logger = logging.getLogger(__name__)

# Bounded so the total wait cannot approach the job watchdog. C2: one
# technical retry per layer, so with the default of 1 the worst case per leg
# is one backoff step (~20-25s with jitter, or the server's own Retry-After);
# the table's later steps only apply if PLAN_V2_RATE_LIMIT_RETRY_ATTEMPTS is
# raised above 1.
# NO RETRY OF ANY KIND (owner, 2026-10-09: exactly three paid calls). A 429 is
# not re-sent: the stage's one call is spent and the job ends with its cause.
# The shared Retry-After pause still holds back NEW dispatches (the gate above).
# Not configurable: an environment variable cannot buy a fourth call.
_MAX_ATTEMPTS = 0
_BACKOFF_SECONDS = (20.0, 45.0, 90.0)
_TOTAL_BUDGET_S = float(os.getenv("PLAN_V2_RATE_LIMIT_RETRY_BUDGET_SECONDS", "180"))

# Markers that mean "capacity right now, try again shortly" — a genuine
# transient rate limit, across the Anthropic, OpenAI and Gemini envelopes.
_RATE_LIMIT_MARKERS = (
    "rate limit",
    "rate_limit",
    "too many requests",
    "overloaded",
)

# NOT a transient marker: Gemini returns RESOURCE_EXHAUSTED as the gRPC status
# for BOTH "too fast right now" and "your account is out of quota". Treating it
# as transient made the quota text unreachable, because the same message carries
# both strings. Genuine transient cases are still caught by the bare 429 status
# and by the explicit markers above.

# Markers that mean the ACCOUNT is out of quota or credit. These also arrive as
# HTTP 429, and treating them as transient is a costly mistake: no amount of
# backoff funds an account, so the retries burn wall-clock and extra billed
# failures for an outcome that cannot change.
#
# Proven live 2026-09-01, job 8785bf8e on build 767cecb — the build that already
# had this retry:
#
#     429 RESOURCE_EXHAUSTED
#     "You exceeded your current quota, please check your plan and billing
#      details"  (ai.google.dev/gemini-api/docs/rate-limits)
#     duration 680s, still PROVIDER_RATE_LIMIT
#
# The first version of this file listed "exceeded your current quota" among the
# retryable markers, so it backed off three times against a permanently
# exhausted account. A hard quota failure must fail immediately instead, with
# no retry on this leg and no failover to another provider either (C2): a
# funded, admitted chain is configuration, not something a request discovers.
# The markers that mean "the account cannot pay" live in ONE place,
# app.services.llm_error_classifier (account_cannot_pay). This file kept its own
# list and the worker kept another; neither recognised OpenAI's 2026 wording
# ("You have no credits remaining. Add credits ..."), so staging slept, retried
# and stored PROVIDER_RATE_LIMIT on an empty account (2026-10-01).


def _status_of(exc: BaseException) -> int | None:
    code = getattr(exc, "status_code", None)
    if isinstance(code, int):
        return code
    resp = getattr(exc, "response", None)
    if resp is not None:
        code = getattr(resp, "status_code", None)
        if isinstance(code, int):
            return code
    return None


def _chain_text(exc: BaseException) -> tuple[str, bool]:
    """Flatten the wrapped exception chain to text, and whether any leg was 429.

    The provider chain re-raises as ``LLMUpstreamError``, so the real status and
    message are only reachable through ``__cause__``/``__context__``. Bounded
    and cycle-safe: an exception graph with a loop must not hang a generation.
    """
    seen: set[int] = set()
    parts: list[str] = []
    saw_429 = False
    node: BaseException | None = exc
    for _ in range(8):
        if node is None or id(node) in seen:
            break
        seen.add(id(node))
        if _status_of(node) == 429:
            saw_429 = True
        parts.append(f"{type(node).__name__}: {node}")
        node = node.__cause__ or node.__context__
    return " | ".join(parts).lower(), saw_429


def _chain(exc: BaseException) -> list[BaseException]:
    """The wrapped exception chain, bounded and cycle-safe."""
    seen: set[int] = set()
    nodes: list[BaseException] = []
    node: BaseException | None = exc
    for _ in range(8):
        if node is None or id(node) in seen:
            break
        seen.add(id(node))
        nodes.append(node)
        node = node.__cause__ or node.__context__
    return nodes


def is_quota_exhausted(exc: BaseException) -> bool:
    """True when the only thing wrong is that an account is out of quota/credit.

    Decided by llm_error_classifier.account_cannot_pay on each wrapped
    exception's provider envelope. Deliberately NOT true when some other leg in
    the chain was merely busy: that case is recoverable and must not be reported
    as a billing problem.
    """
    from app.services.llm_error_classifier import account_cannot_pay

    nodes = _chain(exc)
    if not any(account_cannot_pay(node) for node in nodes):
        return False
    busy = [
        node for node in nodes
        if not account_cannot_pay(node, structured_only=True)
        and any(marker in str(node).lower() for marker in _RATE_LIMIT_MARKERS)
    ]
    return not busy


def is_rate_limited(exc: BaseException) -> bool:
    """True when retrying could plausibly succeed.

    Two callers, not one chain-wide retry: `RateLimitRetryLLMProvider` calls
    this on a single leaf's own exception to decide that leg's one retry
    (C2 — never the whole chain); `fallback_provider._failure_disposition_for_request`
    calls it to decide the SAME thing when refusing failover. A chain failure
    is not one failure either way: `FallbackLLMProvider` names every leg it
    tried, so a single exception can carry both "the primary was rate-limited"
    and "the last leg is out of quota" at once.

    The decision follows the leg that could still recover:

      * ANY leg transiently rate-limited  -> retry. A different provider's
        billing state must not condemn a generation the primary would serve a
        minute later.
      * quota/billing exhaustion and NOTHING transient -> do not retry. No
        backoff funds an account.

    Order matters: a bare 429 status is only taken as transient when no leg
    reports quota exhaustion, because hard quota failures are also 429s.
    """
    from app.services.llm_error_classifier import account_cannot_pay

    if any(getattr(node, 'code', None) == 'GENERATION_SPEND_CAP_REACHED' for node in _chain(exc)):
        return False
    _, saw_429 = _chain_text(exc)
    nodes = _chain(exc)
    exhausted = any(account_cannot_pay(node) for node in nodes)
    transient = any(
        not account_cannot_pay(node, structured_only=True)
        and any(marker in str(node).lower() for marker in _RATE_LIMIT_MARKERS)
        for node in nodes
    )
    if transient:
        return True
    if exhausted:
        return False
    return saw_429


def retry_after_seconds(exc: BaseException) -> float | None:
    """The provider's own Retry-After, in seconds, from the first response that carries it."""
    seen: set[int] = set()
    node: BaseException | None = exc
    for _ in range(8):
        if node is None or id(node) in seen:
            return None
        seen.add(id(node))
        headers = getattr(getattr(node, "response", None), "headers", None)
        value = headers.get("retry-after") if headers is not None else None
        if value is not None:
            try:
                return max(0.0, float(value))
            except (TypeError, ValueError):
                # ponytail: an HTTP-date Retry-After falls back to the backoff table.
                return None
        node = node.__cause__ or node.__context__
    return None


# Spread applied ON TOP of a wait (never below it), as a share of the wait.
_JITTER_SHARE = 0.25


def _exception_label(exc: BaseException) -> str:
    # Never the provider's message text (A02-F4): it can quote the request.
    from app.services.llm_error_classifier import provider_exception_label

    return provider_exception_label(exc)


def _jittered(wait: float) -> float:
    """`wait` plus a random share of it: never shorter than `wait` (LM-18)."""
    return wait + random.uniform(0, _JITTER_SHARE * wait)


class RateLimitGate:
    """The provider's stated pause, shared by every call through one provider.

    LM-18: a 429 whose Retry-After said "30 s" told one generation to wait while
    every other generation in the process kept dispatching into the same cap.
    The gate records the pause; each dispatch waits for it to end (with jitter,
    so the waiting calls do not resume at one instant), bounded by that request's
    own deadline budget. Per process: workers in other processes learn the pause
    from their own 429.
    """

    def __init__(self) -> None:
        self.resume_at = 0.0  # time.monotonic() before which the provider asked for quiet

    def pause_until(self, moment: float) -> None:
        self.resume_at = max(self.resume_at, moment)

    def remaining(self) -> float:
        return max(0.0, self.resume_at - time.monotonic())


class RateLimitRetryLLMProvider:
    """Retries ONE provider leg on a transient rate limit, after its Retry-After.

    Attribute name ``_inner`` is load-bearing: ``llm_factory``'s
    ``active_primary_model()`` walks ``_inner``/``_primary`` to find the leaf
    that authors the plan, so a wrapper that named it anything else would make
    the reported model silently become "".
    """

    def __init__(
        self,
        inner: Any,
        *,
        sleep: Any = asyncio.sleep,
        gate: RateLimitGate | None = None,
        provider_name: str = "",
    ) -> None:
        self._inner = inner
        self._sleep = sleep
        self._gate = gate if gate is not None else RateLimitGate()
        # The configured provider this leg dispatches to; names its gate in the
        # status map (get_status_map). Never inferred from model text.
        self._provider_name = provider_name

    async def call_with_tool(self, request: Any) -> Any:
        from app.features.plan_generation.application.dispatch_budget import (
            assert_dispatch_budget,
            bind_to_generation_deadline,
        )

        stage = getattr(request, "generation_stage", None) or "unknown"
        started = time.monotonic()
        last_exc: BaseException | None = None
        # The pause this call already slept through (its own 429's wait).
        cleared_until = 0.0
        for attempt in range(_MAX_ATTEMPTS + 1):
            # The request was bounded before entering this wrapper. Time spent
            # on the previous attempt and backoff has consumed that window.
            request = bind_to_generation_deadline(request)
            pause = self._gate.remaining() if self._gate.resume_at > cleared_until else 0.0
            if pause > 0:
                # The provider asked for quiet (another call's 429). Wait it out
                # rather than dispatch into the cap; fail typed if the wait does
                # not fit this request's deadline.
                wait = _jittered(pause)
                held = bind_to_generation_deadline(request, additional_seconds=wait)
                assert_dispatch_budget(held, additional_seconds=wait)
                logger.warning(
                    "llm_rate_limit_pause_holding_dispatch stage=%s sleep=%.1fs", stage, wait
                )
                await self._sleep(wait)
                cleared_until = self._gate.resume_at
                request = bind_to_generation_deadline(request)
            try:
                return await self._inner.call_with_tool(request)
            except Exception as exc:  # noqa: BLE001 — re-raised below
                last_exc = exc
                if is_quota_exhausted(exc):
                    # Distinct from a busy provider: this needs a human with a
                    # billing console, not a longer backoff. Named so it is not
                    # buried inside a generic rate-limit story; the provider's
                    # own type/code are logged, never cut off before them.
                    from app.services.llm_error_classifier import provider_exception_label

                    logger.error(
                        "llm_provider_quota_exhausted_not_retrying stage=%s exc=%s",
                        stage,
                        provider_exception_label(exc),
                    )
                    raise
                if not is_rate_limited(exc):
                    raise
                stated = retry_after_seconds(exc)
                if stated is not None:
                    # The provider's stated pause holds back every NEW dispatch
                    # through this provider, whether or not this call is retried.
                    # With no retries the raise below came first, and the pause
                    # was never recorded: the next job hit the limit at once.
                    self._gate.pause_until(time.monotonic() + stated)
                    cleared_until = self._gate.resume_at
                if attempt >= _MAX_ATTEMPTS:
                    logger.error(
                        "llm_rate_limit_retries_exhausted stage=%s attempts=%d waited=%.1fs exc=%s",
                        stage,
                        attempt,
                        time.monotonic() - started,
                        _exception_label(exc),
                    )
                    raise
                floor = (
                    stated
                    if stated is not None
                    else _BACKOFF_SECONDS[min(attempt, len(_BACKOFF_SECONDS) - 1)]
                )
                # JITTER ON EVERY WAIT, NEVER BELOW IT (LM-18). A server-stated
                # wait was taken exactly, so every generation that hit the cap
                # together retried together and hit it again (18 x 429 -> 7
                # failed jobs). The stated wait is the floor; the spread is on top.
                delay = _jittered(floor)
                elapsed = time.monotonic() - started
                if elapsed + delay > _TOTAL_BUDGET_S:
                    logger.error(
                        "llm_rate_limit_budget_exhausted stage=%s waited=%.1fs budget=%.0fs",
                        stage,
                        elapsed,
                        _TOTAL_BUDGET_S,
                    )
                    raise
                after_wait = bind_to_generation_deadline(request, additional_seconds=delay)
                assert_dispatch_budget(after_wait, additional_seconds=delay)
                logger.warning(
                    "llm_rate_limited_retrying stage=%s attempt=%d/%d sleep=%.1fs exc=%s",
                    stage,
                    attempt + 1,
                    _MAX_ATTEMPTS,
                    delay,
                    _exception_label(exc),
                )
                await self._sleep(delay)
        raise last_exc if last_exc is not None else RuntimeError("unreachable")

    async def preflight(self) -> dict:
        preflight = getattr(self._inner, "preflight", None)
        if not callable(preflight):
            raise AttributeError(f"{type(self._inner).__name__} exposes no preflight()")
        return await preflight()

    def get_status_map(self) -> dict:
        """The inner layers' status plus this leg's live dispatch gate.

        The gate is the one process-wide dispatch control the primary-only chain
        holds: while a provider-requested pause runs, every plan dispatch in this
        process waits for it. Forwarding only the inner map dropped that state,
        so a real hold of every generation was reported as "status unavailable"
        (protected health, open root). The gate observes provider-requested
        pauses only - never reachability, 5xx or quota - so a clear gate is
        reported as `dispatch_not_held`, never as a closed (healthy) circuit.
        """
        status = getattr(self._inner, "get_status_map", None)
        inner = status() if callable(status) else {}
        inner = dict(inner) if isinstance(inner, dict) else {}
        if not self._provider_name:
            return inner
        remaining = self._gate.remaining()
        held = remaining > 0.0
        gate = {
            "control": "provider_requested_pause",
            "held": held,
            "resume_in_s": round(remaining, 1) if held else 0.0,
            "scope": "this_process",
        }
        entry = dict(inner.get(self._provider_name) or {})
        entry["rate_gate"] = gate
        if held:
            # Dispatch through this leg is actually stopped until resume.
            entry.update(state="rate_limited", is_open=True, resume_in_s=gate["resume_in_s"])
        elif "state" not in entry:
            entry.update(state="dispatch_not_held", is_open=False, resume_in_s=0.0)
        entry.setdefault("scope", "this_process")
        entry.setdefault("provider_reachability", "unverified")
        inner[self._provider_name] = entry
        return inner
