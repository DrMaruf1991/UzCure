"""FallbackLLMProvider — primary then secondary by typed failure disposition.

Wraps two `LLMProvider` instances. Tries the primary first; if it raises a
failure that means the provider is DOWN (a 5xx other than 408/425/429, or a
connection-class error — C2), it advances to the secondary. Everything else
stays on the primary's leg: a 429 (retried once at the leaf by
RateLimitRetryLLMProvider, never replayed here), a forced-tool contract miss,
quota/account/model faults, and request or schema defects, which would fail
identically on every provider.

When every configured provider is exhausted by a provider-local failure, this
boundary raises one domain-level `LLMUpstreamError`. Request and schema defects
remain unchanged so callers can distinguish an invalid request from unavailable
generation capacity.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace

from app.services.circuit_breaker import RedisCircuitBreaker
from app.features.plan_generation.application.ports import (
    LLMProvider,
    LLMRequest,
    LLMResponse,
)
from app.features.plan_generation.application.candidate_recovery import _local_runtime_failure
from app.features.plan_generation.domain.errors import (
    ContextOverflowError,
    LLMTimeoutError,
    LLMUpstreamError,
    ToolCallMissingError,
)
from app.services.llm_error_classifier import (
    ProviderFailureDisposition,
    ProviderFailureKind,
    classify_provider_failure,
)
from app.features.plan_generation.infrastructure.rate_limit_retry_provider import (
    is_quota_exhausted,
    is_rate_limited,
)

logger = logging.getLogger(__name__)


class FallbackLLMProvider(LLMProvider):
    def __init__(
        self,
        *,
        primary: LLMProvider,
        fallback: LLMProvider,
        primary_name: str = "primary",
        fallback_name: str = "fallback",
        primary_breaker: RedisCircuitBreaker | None = None,
        fallback_breaker: RedisCircuitBreaker | None = None,
    ) -> None:
        self._primary = primary
        self._fallback = fallback
        self._primary_name = primary_name
        self._fallback_name = fallback_name
        # Circuit breaker for the primary leaf. The fallback's own breaker is
        # carried here only when the fallback is a LEAF (not another Fallback,
        # which owns its breaker internally). See get_status_map().
        self._primary_breaker = primary_breaker
        self._fallback_breaker = fallback_breaker

    async def call_with_tool(self, req: LLMRequest) -> LLMResponse:
        # Circuit-breaker gate: if the primary's circuit is open, skip it and go
        # straight to the fallback (record nothing — we did not call the primary).
        if self._primary_breaker is not None and self._primary_breaker.is_open:
            logger.warning(
                "llm_primary_circuit_open_skipping primary=%s fallback=%s",
                self._primary_name,
                self._fallback_name,
            )
            return await self._call_fallback(req, primary_exc=None)
        try:
            resp = await self._primary.call_with_tool(req)
            if self._primary_breaker is not None:
                self._primary_breaker.record_success()
            return resp
        except Exception as exc:  # noqa: BLE001 — we re-raise non-retryable
            disposition = _failure_disposition_for_request(exc, req)
            if not disposition.failover:
                raise
            if self._primary_breaker is not None and disposition.count_for_breaker:
                self._primary_breaker.record_failure()
            logger.warning(
                "llm_primary_failed_failing_over primary=%s fallback=%s error_type=%s status=%s",
                self._primary_name,
                self._fallback_name,
                type(exc).__name__,
                disposition.status,
            )
            return await self._call_fallback(req, primary_exc=exc)

    async def _call_fallback(
        self, req: LLMRequest, *, primary_exc: BaseException | None
    ) -> LLMResponse:
        """Call the fallback leg, recording its breaker outcome when the fallback
        is a leaf (a nested Fallback records its own internally)."""
        try:
            resp = await self._fallback.call_with_tool(req)
            if self._fallback_breaker is not None:
                self._fallback_breaker.record_success()
            return resp
        except Exception as fallback_exc:  # noqa: BLE001
            disposition = _failure_disposition_for_request(fallback_exc, req)
            # Only a failure that means THIS leg is down opens its breaker — a
            # 429 or an overloaded 5xx stays on its leg (C2) and must not count
            # against it either, matching the primary's own guard above (which
            # never reaches record_failure() when disposition.failover is False).
            if (
                self._fallback_breaker is not None
                and disposition.failover
                and disposition.count_for_breaker
            ):
                self._fallback_breaker.record_failure()
            logger.error(
                "llm_fallback_failed primary=%s fallback=%s primary_type=%s fallback_type=%s status=%s",
                self._primary_name,
                self._fallback_name,
                type(primary_exc).__name__ if primary_exc else "circuit_open",
                type(fallback_exc).__name__,
                disposition.status,
            )
            if disposition.failover:
                # CARRY EVERY LEG, NOT JUST THE LAST ONE.
                #
                # This used to raise with only `fallback_exc` chained; the
                # primary's failure was logged and then discarded. Two costs,
                # both paid live:
                #
                #  * Diagnosis. A failed generation's stored error_detail showed
                #    only the final leg, so job 8785bf8e read as a pure Gemini
                #    quota problem with no way to know what the OpenAI models
                #    had done first.
                #  * Classification. Callers decide retryability from the raised
                #    exception. A TRANSIENT rate limit on the primary followed by
                #    a PERMANENT quota exhaustion on the last leg was
                #    indistinguishable from quota exhaustion everywhere — so a
                #    generation a retry would have saved could be abandoned on
                #    the strength of a different provider's billing state.
                #
                # Nested chains compose: an inner chain's message already lists
                # its own legs, so the outer frame appends rather than replaces.
                legs = [
                    f"{self._primary_name}: "
                    + (
                        f"{type(primary_exc).__name__}: {primary_exc}"[:300]
                        if primary_exc is not None
                        else "circuit_open"
                    ),
                    f"{self._fallback_name}: {type(fallback_exc).__name__}: {fallback_exc}"[:300],
                ]
                raise LLMUpstreamError(
                    "No configured generation provider is currently available. "
                    "Legs: " + " || ".join(legs)
                ) from fallback_exc
            raise

    async def preflight(self) -> dict:
        """Preflight the CHAIN, not just the primary leg.

        HISTORY, AND WHY THIS CHANGED TWICE.

        First this method did not exist, so `run_llm_preflight`'s
        ``getattr(provider, "preflight", None)`` was always None: the boot gate
        silently skipped while reporting ok=True — a check that never ran,
        indistinguishable from one that passed (D-03).

        It was then added delegating ONLY to the primary, reasoning that a
        degraded BACKUP must not fail the boot. That half was right. The mirror
        case was not, and it took production down on 2026-07-22:

            INFO   llm_fallback_chain_active order=['anthropic', 'openai']
            ERROR  [CRITICAL] LLM preflight FAILED  model=claude-opus-4-8
                   error=bad_request  'Your credit balance is too low...'
            RuntimeError: Deployment blocked

        A working anthropic→openai chain was built, with OpenAI keyed and
        healthy, and the app then refused to boot because the PRIMARY's billing
        balance was empty. Authentication, patient records and every clinical
        screen were unreachable for a reason the runtime is explicitly designed
        to survive. The container crash-looped every ~3 minutes.

        THE RULE NOW: the boot gate exists to catch a deploy that CANNOT SERVE.
        A chain with at least one healthy leg can serve, so it boots — loudly
        marked degraded. Only a chain where EVERY leg fails is the deterministic
        misconfiguration the gate was built for, and only that blocks boot.

        What this deliberately does NOT change: which model authors a clinical
        plan. Request-time failover keeps its existing rules (owner decisions
        2026-07-01, reversed 2026-07-07) — a non-transient primary error still
        surfaces rather than silently re-routing a clinical plan to a backup.
        This method governs BOOTING, not authorship.

        Walks nested chains: Fallback(A, Fallback(B, C)) tries A, then B, then C.
        """

        async def _leg(provider, name: str) -> dict:
            pf = getattr(provider, "preflight", None)
            if not callable(pf):
                return {
                    "ok": False,
                    "transient": True,
                    "provider": type(provider).__name__,
                    "model": getattr(provider, "_model", None),
                    "error_type": "preflight_unavailable",
                    "message": (
                        f"'{name}' exposes no preflight() — model/key NOT validated at boot"
                    ),
                    "latency_ms": 0,
                }
            try:
                return await pf()
            except Exception as e:  # noqa: BLE001 — a raising leg must not abort the sweep
                return {
                    "ok": False,
                    "transient": True,
                    "provider": type(provider).__name__,
                    "model": getattr(provider, "_model", None),
                    "error_type": "preflight_raised",
                    "message": f"'{name}' preflight raised: {e}",
                    "latency_ms": 0,
                }

        primary_pf = await _leg(self._primary, self._primary_name)
        if primary_pf.get("ok"):
            return primary_pf

        # Primary is down. Can anything else serve? A nested Fallback answers for
        # its whole subtree, so this covers chains of any depth.
        fallback_pf = await _leg(self._fallback, self._fallback_name)
        if fallback_pf.get("ok"):
            # Carry forward the legs the FALLBACK already reported dead (it may
            # itself be a nested chain that skipped past its own primary), then
            # prepend ours. Reading this from primary_pf instead lost the inner
            # chain's casualties, so a three-leg outage named only the outermost.
            degraded_from = list(fallback_pf.get("degraded_from") or [])
            degraded_from.insert(
                0,
                {
                    "provider": self._primary_name,
                    "error_type": primary_pf.get("error_type"),
                    "message": primary_pf.get("message"),
                },
            )
            out = dict(fallback_pf)
            out["ok"] = True
            out["degraded"] = True
            out["degraded_from"] = degraded_from
            # NAME THE LEG THAT ACTUALLY ANSWERS, not the next one in line.
            # self._fallback_name is the HEAD of the fallback subtree. When that
            # subtree is itself a chain whose own primary is also dead, the leg
            # serving is deeper — so reporting self._fallback_name names a DEAD
            # provider as the one serving. Observed in production 2026-07-25:
            # /health said "serving via 'deepseek'" while model=claude-opus-4-8,
            # because openai (quota) AND deepseek (retired model) were both dead
            # and anthropic was carrying the traffic. That is the same
            # wrong-vendor-mid-incident failure the DeepSeek preflight override
            # already exists to prevent, reached from the other side.
            # fallback_pf is the RESOLVED result of the subtree, so its
            # "provider" is the leg that answered, at any depth.
            serving = fallback_pf.get("provider") or self._fallback_name
            out["message"] = (
                f"primary '{self._primary_name}' failed preflight "
                f"({primary_pf.get('error_type')}); serving via "
                f"'{serving}'. Plan generation is DEGRADED. "
                f"dead legs: {', '.join(str(d.get('provider')) for d in degraded_from)}"
            )
            return out

        # Every leg is unusable — this is the deploy the gate exists to stop.
        return {
            "ok": False,
            # Non-transient only when BOTH legs are non-transient: one transient
            # failure means a retry could still recover the chain, and a boot
            # block is the wrong response to that.
            "transient": bool(primary_pf.get("transient") or fallback_pf.get("transient")),
            "provider": type(self._primary).__name__,
            "model": primary_pf.get("model"),
            "error_type": primary_pf.get("error_type") or "chain_unavailable",
            "message": (
                f"no usable provider: '{self._primary_name}' "
                f"({primary_pf.get('error_type')}: {primary_pf.get('message')}); "
                f"'{self._fallback_name}' "
                f"({fallback_pf.get('error_type')}: {fallback_pf.get('message')})"
            ),
            "latency_ms": 0,
        }

    def get_status_map(self) -> dict:
        """Per-provider circuit-breaker status for the whole nested chain.
        Walks the structure: this node reports its primary's breaker, then merges
        the fallback's map (nested Fallback) or the fallback leaf's breaker."""
        out: dict = {}
        if self._primary_breaker is not None:
            out[self._primary_name] = self._primary_breaker.get_status()
        fb_map = getattr(self._fallback, "get_status_map", None)
        if callable(fb_map):
            out.update(self._fallback.get_status_map())
        # A leaf's accounting wrapper can expose an empty status map. Its
        # breaker still belongs to this fallback node and must stay visible.
        if self._fallback_breaker is not None:
            out[self._fallback_name] = self._fallback_breaker.get_status()
        return out


# A request timeout, a too-early and a rate limit are not a provider being down.
_NOT_DOWN_STATUSES = frozenset({408, 425, 429})


def _failure_disposition_for_request(exc: BaseException, req: LLMRequest):
    """Whether this failure may move the SAME request to the next provider (C2).

    Only a provider that is DOWN — a 5xx or no connection — is repaired by
    another provider. Everything else stays on its leg:

    * malformed or truncated output: the candidate's recovery retries once on
      the same tier with a larger envelope; a backup would re-pay the same work;
    * 429: retried once on its own leg after Retry-After (RateLimitRetryLLMProvider
      wraps each leaf), never by replaying the chain from the primary;
    * quota, credit, auth, unknown model: fails fast; a funded, admitted chain is
      configuration (P0-T2), not something a request discovers;
    * timeouts: a work-size fault (audit A-F6); a slower provider cannot finish it.
    """
    if _local_runtime_failure(exc) or getattr(exc, "code", None) in {
        "CANDIDATE_JOB_BUDGET_BOUNDARY",
        "PHYSICAL_CALL_CAP_REACHED",
        "GENERATION_SPEND_CAP_REACHED",
        # No ledger open: the backup's leaf refuses it identically, and a
        # local refusal says nothing about whether a provider is down (A7).
        "UNLEDGERED_DISPATCH",
    }:
        return ProviderFailureDisposition(ProviderFailureKind.REQUEST_INVALID, False, False)
    if isinstance(exc, ContextOverflowError):
        return ProviderFailureDisposition(
            ProviderFailureKind.REQUEST_INVALID, failover=False, count_for_breaker=False
        )
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError, LLMTimeoutError)):
        return ProviderFailureDisposition(
            ProviderFailureKind.TRANSIENT_UNAVAILABLE, False, False, status=None
        )
    if isinstance(exc, ToolCallMissingError):
        return ProviderFailureDisposition(
            ProviderFailureKind.CAPABILITY_UNAVAILABLE, False, False, status=None
        )
    disposition = classify_provider_failure(exc)
    names = {cls.__name__ for cls in type(exc).__mro__}
    down = (
        disposition.kind is ProviderFailureKind.TRANSIENT_UNAVAILABLE
        and disposition.status not in _NOT_DOWN_STATUSES
        and "RateLimitError" not in names
        and not is_rate_limited(exc)
        and not is_quota_exhausted(exc)
    )
    return replace(disposition, failover=down)
