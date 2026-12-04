"""
Claude-only LLM Router (v3.0)
================================

Single-provider router for UzCure plan generation. Previously supported
OpenAI GPT-4o and Google Gemini as failover providers; those
have been removed to guarantee consistent medical-grade output quality.

Only Anthropic Claude (settings.CLAUDE_MODEL, default claude-opus-4-7) is
supported. A per-Claude circuit breaker remains for health monitoring /
rate-limit protection, but there is no failover target — when Claude is
unavailable, callers receive the raised exception and fall back to the
deterministic plan builder.

Usage:

    router = get_llm_router()
    result = await router.generate(prompt, max_tokens=8192, system_instruction=PURPOSE)

"""

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import Any

from app.core.config import settings
from app.services.llm_error_classifier import (
    ErrorClass,
    classify_error,
    should_count_for_breaker,
    should_retry,
)
from app.services.model_capabilities import get_capabilities

logger = logging.getLogger(__name__)

# ============================================================================
# SYSTEM INSTRUCTION
# ============================================================================

class PurposeInstructionRequired(ValueError):
    """A router call without its own purpose-specific system instruction.

    There is deliberately no default instruction. One shared plan-generator
    persona with plan-prescription rules used to be the implicit
    system message of every caller that passed none -- patient education cards,
    board questions, clinical cases, support -- so each was framed as a plan
    generator. Each caller states its own purpose (the system message is the
    caller's), and the router refuses a missing or blank one before any request.
    """


def _purpose_instruction(system_instruction) -> str:
    if not isinstance(system_instruction, str) or not system_instruction.strip():
        raise PurposeInstructionRequired(
            "Every LLM call must pass its own purpose-specific system_instruction"
        )
    return system_instruction

import random as _random

# NOTE: legacy status-code tables are kept for any external callers that imported
# them, but the router itself no longer uses them — classification goes through
# :func:`app.services.llm_error_classifier.classify_error`.
TRANSIENT_ERRORS = {408, 425, 429, 500, 502, 503, 504, 529}
NON_RETRYABLE_ERRORS = {400, 401, 403, 404, 409, 410, 422}


async def _backoff_delay(attempt: int, base: float = 2.0, max_delay: float = 30.0):
    """Exponential backoff with full jitter (AWS best practice)."""
    delay = min(base * (2**attempt), max_delay)
    jittered = _random.uniform(0, delay)
    logger.info(f"[Backoff] Attempt {attempt + 1}: waiting {jittered:.1f}s")
    await asyncio.sleep(jittered)


def _is_transient_error(error) -> bool:
    """Legacy wrapper. Kept for back-compat with in-tree imports; the router
    itself uses :func:`should_retry` / :func:`should_count_for_breaker` from
    :mod:`app.services.llm_error_classifier` directly.

    Accepts either a live exception instance or a stringified error (older
    callers pass the rendered message from an ``errors`` list).
    """
    if isinstance(error, BaseException):
        return classify_error(error) is ErrorClass.TRANSIENT
    # String fallback — build a throwaway exception so the classifier's
    # keyword-fallback path applies, then delegate.
    return classify_error(Exception(str(error))) is ErrorClass.TRANSIENT


def _apply_sampling_params(
    req: dict[str, Any],
    *,
    model_id: str,
    temperature: float | None,
    top_p: float | None = None,
    top_k: int | None = None,
) -> None:
    """Mutate ``req`` in place, adding only those sampling params that the
    target model will accept. All three (``temperature``, ``top_p``, ``top_k``)
    are consulted via :mod:`app.services.model_capabilities`.

    A parameter passed as ``None`` is never added. Dropped parameters log at
    DEBUG level once per call so the behavior is observable but not noisy.
    """
    caps = get_capabilities(model_id)
    _dropped = []
    if temperature is not None:
        if caps.supports_temperature:
            req["temperature"] = temperature
        else:
            _dropped.append(f"temperature={temperature}")
    if top_p is not None:
        if caps.supports_top_p:
            req["top_p"] = top_p
        else:
            _dropped.append(f"top_p={top_p}")
    if top_k is not None:
        if caps.supports_top_k:
            req["top_k"] = top_k
        else:
            _dropped.append(f"top_k={top_k}")
    if _dropped:
        logger.debug(
            "[Claude] Dropped sampling params for model '%s' (model does not accept them): %s",
            model_id,
            ", ".join(_dropped),
        )


# FIX-W14 (2026-04-01): Structured failure when tool-use exhausts Claude.
# Text-only can't verify citations — raises this instead so engine can WITHHELD.
class ToolExhaustedError(Exception):
    """Claude tool-use provider failed. Caller should WITHHELD, not fall back to text-only."""

    pass


@dataclass
class LLMResponse:
    """Standardized response from the Claude provider."""

    text: str
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    estimated_cost_usd: float = 0.0
    cached: bool = False
    # 2026-04-22 v5 (BUG-A5): truncation signal so callers can branch on
    # partial output instead of accepting it silently. Set by the tool-use
    # loop when ``response.stop_reason == "max_tokens"``.
    truncated: bool = False
    stop_reason: str | None = None
    tool_rounds_used: int = 0


@dataclass
class CircuitBreaker:
    """Per-provider circuit breaker state (kept for health-monitoring of Claude)."""

    failures: int = 0
    threshold: int = 3
    open_until: float = 0.0
    cooldown_seconds: int = 120  # 2 min

    @property
    def is_open(self) -> bool:
        if self.failures >= self.threshold:
            if time.time() < self.open_until:
                return True
            self.failures = self.threshold - 1
        return False

    def record_failure(self):
        self.failures += 1
        if self.failures >= self.threshold:
            self.open_until = time.time() + self.cooldown_seconds
            logger.error(f"[CircuitBreaker] OPENED - will retry in {self.cooldown_seconds}s")

    def record_success(self):
        self.failures = 0
        self.open_until = 0.0


# ============================================================================
# COST TABLE (per 1M tokens)
# ============================================================================

COST_TABLE = {
    # Claude pricing per 1M tokens (source: anthropic.com/pricing, 2026-04-25)
    "claude-opus-4-7": {"input": 5.0, "output": 25.0},
    "claude-opus-4-6": {"input": 15.0, "output": 75.0},
    "claude-sonnet-4-6": {"input": 3.0, "output": 15.0},
    "claude-sonnet-4-20250514": {"input": 3.0, "output": 15.0},
    "claude-haiku-4-5-20251001": {"input": 0.8, "output": 4.0},
    # OpenAI pricing per 1M tokens (source: openai.com/pricing, 2026-04-25)
    "gpt-5.4": {"input": 5.0, "output": 20.0},
    "gpt-5": {"input": 5.0, "output": 20.0},
    "gpt-5-mini": {"input": 1.0, "output": 4.0},
    "gpt-4.1": {"input": 2.0, "output": 8.0},
    "gpt-4.1-mini": {"input": 0.4, "output": 1.6},
    "gpt-4o": {"input": 2.5, "output": 10.0},
    "gpt-4o-mini": {"input": 0.15, "output": 0.6},
    # Google Gemini pricing per 1M tokens (source: ai.google.dev/pricing, 2026-04-25)
    "gemini-2.5-pro": {"input": 1.25, "output": 10.0},
    "gemini-2.5-flash": {"input": 0.30, "output": 2.5},
    "gemini-2.0-flash": {"input": 0.10, "output": 0.40},
    "gemini-1.5-pro": {"input": 1.25, "output": 5.0},
}


def estimate_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    costs = COST_TABLE.get(model, {"input": 15.0, "output": 75.0})
    return round(
        (input_tokens * costs["input"] / 1_000_000) + (output_tokens * costs["output"] / 1_000_000),
        6,
    )


def _ledgered(provider: str, model: str, send, usage):
    """One physical request through the write-ahead usage ledger (D4).

    Every provider request of this router passes here, so this is where a scheduled job's paid
    call is refused while SCHEDULED_LLM_JOBS_ENABLED is false (F-11): before the ledger reserves a
    row, so nothing is sent and nothing is billed. A request-path call carries no job marker.
    """
    from app.core.scheduled_llm_gate import refuse_scheduled_llm_call
    from app.services.llm_usage_ledger import ledger_call

    refuse_scheduled_llm_call(f"{provider}:{model}")
    return ledger_call(provider, model, send, usage=usage,
                       price=lambda tokens_in, tokens_out: _known_price(model, tokens_in, tokens_out))


def _known_price(model: str, tokens_in: int, tokens_out: int) -> float | None:
    """A price only for a model in COST_TABLE; an unlisted model's cost stays unknown."""
    if model not in COST_TABLE:
        return None
    return estimate_cost(model, tokens_in, tokens_out)


def _anthropic_usage(response):
    usage = getattr(response, "usage", None)
    return (getattr(usage, "input_tokens", None), getattr(usage, "output_tokens", None))


def _openai_usage(response):
    usage = getattr(response, "usage", None)
    return (getattr(usage, "prompt_tokens", None), getattr(usage, "completion_tokens", None))


def _gemini_usage(response):
    usage = getattr(response, "usage_metadata", None)
    return (getattr(usage, "prompt_token_count", None), getattr(usage, "candidates_token_count", None))


# ============================================================================
# PROVIDER
# ============================================================================


class BaseProvider:
    """Abstract LLM provider."""

    name: str = "base"
    model: str = ""

    async def generate(
        self,
        prompt: str,
        max_tokens: int = 8192,
        images: list | None = None,
        model_override: str | None = None,
        temperature: float | None = None,
        *,
        system_instruction: str,
        disable_thinking: bool = False,
    ) -> LLMResponse:
        raise NotImplementedError

    async def generate_with_tools(
        self,
        prompt: str,
        system_instruction: str,
        tools: list,
        tool_dispatcher,
        max_tokens: int = 8192,
        max_retries: int = 1,
        max_tool_rounds: int = 0,
        cumulative_timeout_override: float = 0,
    ) -> LLMResponse:
        raise NotImplementedError


class ClaudeProvider(BaseProvider):
    name = "claude"

    @property
    def model(self):
        return settings.CLAUDE_MODEL

    def __init__(self):
        import anthropic

        self.client = anthropic.AsyncAnthropic(
            api_key=settings.ANTHROPIC_API_KEY,
            # D4: no SDK-hidden retries. Every physical request is ledgered
            # (llm_usage_ledger); the router's own retry loop owns retries.
            max_retries=0,
        )

    def _thinking_config(self, max_tokens: int, model_id: str = "") -> dict | None:
        """Build thinking config if extended thinking is enabled and budget is valid.

        Safety guard: checks SDK version at runtime. The 'thinking' parameter
        requires anthropic >= 0.49.0. If SDK is older, returns None to avoid
        'unexpected keyword argument' crash that kills all Claude attempts.

        Opus 4.7+ uses adaptive thinking only — budget_tokens is not supported
        and causes API 400 errors. Earlier models use enabled+budget_tokens.
        """
        if not getattr(settings, "CLAUDE_EXTENDED_THINKING_ENABLED", False):
            return None

        # ── SDK version guard (B1 fix) ──
        try:
            import anthropic

            ver = tuple(int(x) for x in anthropic.__version__.split(".")[:2])
            if ver < (0, 49):
                logger.warning(
                    f"[Claude] Extended thinking requested but SDK {anthropic.__version__} "
                    f"< 0.49.0. Disabling thinking to prevent API rejection."
                )
                return None
        except Exception as _ver_err:
            # A version-parse failure (e.g. a pre-release segment like "0rc1")
            # silently dropped extended thinking with no log, unlike the guarded
            # path above — a silent reasoning-tier downgrade. Log it so the
            # degrade is observable.
            logger.warning(
                "[Claude] Could not determine anthropic SDK version (%s); "
                "disabling extended thinking for this request.",
                _ver_err,
            )
            return None

        # Opus 4.7+ requires adaptive thinking — budget_tokens causes API 400
        _model = model_id or getattr(settings, "CLAUDE_MODEL", "")
        if _model.startswith("claude-opus-4-7"):
            return {"type": "adaptive"}

        budget = int(getattr(settings, "CLAUDE_EXTENDED_THINKING_BUDGET_TOKENS", 0) or 0)
        if budget < 1024 or max_tokens <= 1024:
            return None

        if max_tokens < 5120:
            logger.info(
                f"[Claude] Thinking disabled: max_tokens={max_tokens} too small for extended thinking"
            )
            return None
        return {"type": "enabled", "budget_tokens": min(budget, max_tokens - 4096)}

    def _build_user_content(self, prompt: str, images: list | None = None):
        """Build user message content with optional images for Vision."""
        if not images:
            return prompt
        content_blocks: list[dict[str, Any]] = []
        for img in images:
            content_blocks.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": img.get("media_type", "image/jpeg"),
                        "data": img["data"],
                    },
                }
            )
        content_blocks.append({"type": "text", "text": prompt})
        return content_blocks

    def _extract_text(self, response) -> str:
        """Extract only text blocks (skip thinking blocks)."""
        out = []
        for block in getattr(response, "content", []) or []:
            if getattr(block, "type", None) == "text":
                out.append(getattr(block, "text", "") or "")
        return "".join(out).strip()

    async def generate(
        self,
        prompt: str,
        max_tokens: int = 8192,
        images: list | None = None,
        model_override: str | None = None,
        temperature: float | None = None,
        *,
        system_instruction: str,
        disable_thinking: bool = False,
    ) -> LLMResponse:
        """Generate a Claude completion.

        model_override: If set, use this specific Claude model ID for this call
            (e.g. "claude-haiku-4-5-20251001" for lightweight classification).
            When unset, falls back to self.model (settings.CLAUDE_MODEL).
        temperature: Override :data:`settings.LLM_TEMPERATURE` for this call.
            Only actually sent to Anthropic if the target model accepts it
            (see :mod:`app.services.model_capabilities`); silently dropped
            otherwise with a single-line log so callers aren't surprised.
        system_instruction: The caller's own purpose-specific system prompt.
            Required; there is no default (PurposeInstructionRequired).
        disable_thinking: Force-disable extended thinking for this call even if
            CLAUDE_EXTENDED_THINKING_ENABLED=true. Use for safety-floor / Phase 0
            plans where thinking overhead causes timeout without benefit.
        """
        start = time.time()
        _model_id = model_override or self.model
        _sys_text = _purpose_instruction(system_instruction)

        req = dict(
            model=_model_id,
            max_tokens=max_tokens,
            system=[
                {
                    "type": "text",
                    "text": _sys_text,
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            messages=[{"role": "user", "content": self._build_user_content(prompt, images)}],
        )

        thinking = (
            None if disable_thinking else self._thinking_config(max_tokens, model_id=_model_id)
        )
        if disable_thinking:
            logger.info(
                f"[Claude] Extended thinking DISABLED (disable_thinking=True, max_tokens={max_tokens})"
            )
        if thinking:
            req["thinking"] = thinking
            logger.info(
                f"[Claude] Extended thinking ON, type={thinking.get('type')}, budget={thinking.get('budget_tokens', 'adaptive')}"
            )
        else:
            # DURABLE FIX (2026-04-22): capability-driven sampling param injection.
            # Opus 4.7 and future models may reject ``temperature`` with 400. The
            # capability registry is the single source of truth. See docstring of
            # :mod:`app.services.model_capabilities` for the why.
            _apply_sampling_params(
                req,
                model_id=_model_id,
                temperature=(settings.LLM_TEMPERATURE if temperature is None else temperature),
            )

        _timeout = float(getattr(settings, "LLM_TIMEOUT_CLAUDE", 120))
        try:
            async def _stream_final(r=req):
                async with self.client.messages.stream(**r) as _stream:
                    return await _stream.get_final_message()

            response = await asyncio.wait_for(
                _ledgered("anthropic", _model_id, _stream_final, _anthropic_usage),
                timeout=_timeout,
            )
        except asyncio.TimeoutError:
            raise asyncio.TimeoutError(
                f"Claude generate() timed out after {_timeout:.0f}s "
                f"(max_tokens={max_tokens}, thinking={'on' if thinking else 'off'})"
            )
        except (TypeError, AttributeError) as _se:
            logger.warning(f"[Claude] .stream() unavailable ({_se}), using .create()")
            _fb = dict(req)
            if _fb.get("max_tokens", 0) > 16000:
                _fb["max_tokens"] = 16000
            response = await asyncio.wait_for(
                _ledgered("anthropic", _model_id, lambda: self.client.messages.create(**_fb), _anthropic_usage),
                timeout=_timeout,
            )

        latency = int((time.time() - start) * 1000)
        text = self._extract_text(response)

        return LLMResponse(
            text=text,
            provider=self.name,
            model=_model_id,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            latency_ms=latency,
            estimated_cost_usd=estimate_cost(
                _model_id, response.usage.input_tokens, response.usage.output_tokens
            ),
        )

    async def generate_with_tools(
        self,
        prompt: str,
        system_instruction: str,
        tools: list,
        tool_dispatcher,
        max_tokens: int = 8192,
        max_tool_rounds: int = 0,  # 0 = use settings.CLAUDE_MAX_TOOL_ROUNDS
        cumulative_timeout_override: float = 0,
    ) -> LLMResponse:
        """Claude Tool Use multi-turn loop.

        1. Send prompt + tool definitions
        2. If Claude calls tools, dispatch them and send results back
        3. Repeat until Claude returns final text (stop_reason=end_turn)
        4. Return aggregated response

        No automatic token retry: if max_tokens is hit, the truncated response
        is returned with a warning. Caller is responsible for fallback decisions.
        """
        # Resolve configurable limits from settings (env-overridable)
        if max_tool_rounds == 0:
            max_tool_rounds = getattr(settings, "CLAUDE_MAX_TOOL_ROUNDS", 12)

        _round_timeout = getattr(settings, "CLAUDE_TOOL_ROUND_TIMEOUT", 300)
        _cumulative_timeout = getattr(settings, "CLAUDE_TOOL_CUMULATIVE_TIMEOUT", 480)

        # AUDIT-2026-04-22 (BUG-A1 FIX): override REPLACES the env default.
        #
        # Root cause: previous code used min(setting, override) which silently
        # DISCARDED any caller-computed budget larger than the env default of
        # 480s. The plan-generation worker computes a pipeline-aware
        # remaining-budget (typically 501s for ultra-complex cases after
        # PreFlight + v61 overhead) and passes it as the override.
        # The `min()` clamp inverted the override semantic: instead of "this
        # value replaces the default," it became "this value may only lower
        # the default." That cost 21s of necessary margin and was a primary
        # contributor to Habib's 2026-04-20 case timeouts.
        #
        # Upper bound is enforced separately by the outer pipeline timeout
        # and by the per-round ceiling below (3 × round_timeout = 540s), so removing
        # this clamp does not uncap anything — it just lets the caller's
        # pipeline-aware value actually take effect.
        if cumulative_timeout_override > 0:
            _env_default = _cumulative_timeout
            _cumulative_timeout = cumulative_timeout_override
            logger.info(
                f"[LLMRouter] Cumulative timeout override: "
                f"setting={_env_default}s → caller={cumulative_timeout_override:.0f}s "
                f"(BUG-A1 FIX: override replaces, not min-clamp)"
            )

        _min_plan_chars = getattr(settings, "CLAUDE_MIN_PLAN_OUTPUT_CHARS", 500)

        start = time.time()
        total_input_tokens = 0
        total_output_tokens = 0

        # OPT-2026-05: 2-block prompt cache. Split at the variable "PATIENT CASE
        # HISTORY" marker so the stable prefix (system instructions, FILTERED
        # EXERCISE POOL, CLINICAL GUIDELINES, DRUG SAFETY, etc — typically
        # 20-25K tokens) is cached across all requests with the same registry
        # and guideline versions. Only the small case-history suffix is
        # uncached. Combined with the system-block cache breakpoint above, that
        # gives Anthropic 2 cache hits per request and slashes TTFT on the
        # first round by 30-90s.
        _case_marker = "## PATIENT CASE HISTORY"
        _split_idx = prompt.find(_case_marker)
        if _split_idx > 1024:
            _stable_prefix = prompt[:_split_idx]
            _variable_suffix = prompt[_split_idx:]
            user_content = [
                {
                    "type": "text",
                    "text": _stable_prefix,
                    "cache_control": {"type": "ephemeral"},
                },
                {
                    "type": "text",
                    "text": _variable_suffix,
                },
            ]
        else:
            # Marker missing or prompt too short — single cached block.
            user_content = [
                {
                    "type": "text",
                    "text": prompt,
                    "cache_control": {"type": "ephemeral"},
                }
            ]
        messages = [{"role": "user", "content": user_content}]

        # Track final response across iterations for the post-loop fallback path.
        response = None

        for round_num in range(max_tool_rounds + 1):
            # Cumulative time guard — bail early so caller can fall back.
            _elapsed = time.time() - start
            if _elapsed > _cumulative_timeout:
                logger.warning(
                    f"[ClaudeTools] Cumulative time {_elapsed:.0f}s > {_cumulative_timeout}s after "
                    f"{round_num} rounds. Bailing to preserve budget for caller-side fallback."
                )
                raise TimeoutError(f"cumulative_tool_timeout_{_elapsed:.0f}s")

            tool_req = dict(
                model=self.model,
                max_tokens=max_tokens,
                system=[
                    {
                        "type": "text",
                        "text": system_instruction,
                        "cache_control": {"type": "ephemeral"},
                    }
                ],
                tools=tools,
                messages=messages,
            )

            # Thinking DISABLED for tool-use rounds. Structured JSON output doesn't benefit
            # from thinking, and thinking adds 30-60s overhead per round.
            # DURABLE FIX (2026-04-22): capability-driven sampling param injection (see
            # :mod:`app.services.model_capabilities`).
            _apply_sampling_params(
                tool_req,
                model_id=self.model,
                temperature=settings.LLM_TEMPERATURE,
            )

            try:
                # OPT-2026-05: per-round cap = min(remaining_cumulative, round_timeout).
                # Previously used `* 3` ceiling which let a single stuck round burn
                # ~720s of the 540s cumulative budget. Hard cap each round to the
                # configured round_timeout — gives the cumulative budget a fair
                # chance to stop a runaway provider.
                if _cumulative_timeout:
                    _remaining = max(30.0, _cumulative_timeout - _elapsed)
                    _tool_timeout = min(float(_round_timeout), _remaining)
                else:
                    _tool_timeout = float(_round_timeout)

                try:
                    async def _tool_final(r=tool_req):
                        async with self.client.messages.stream(**r) as _tool_stream:
                            return await _tool_stream.get_final_message()

                    response = await asyncio.wait_for(
                        _ledgered("anthropic", tool_req.get("model", ""), _tool_final, _anthropic_usage),
                        timeout=_tool_timeout,
                    )
                except (TypeError, AttributeError) as _stream_err:
                    logger.warning(
                        f"[ClaudeTools] .stream() unavailable for tools ({_stream_err}), "
                        f"using .create() fallback"
                    )
                    response = await asyncio.wait_for(
                        _ledgered("anthropic", tool_req.get("model", ""),
                                  lambda r=tool_req: self.client.messages.create(**r), _anthropic_usage),
                        timeout=_tool_timeout,
                    )

            except asyncio.TimeoutError:
                logger.warning(
                    f"[ClaudeTools] Round {round_num + 1} timed out ({_tool_timeout:.0f}s). "
                    "Raising to trigger caller-side fallback."
                )
                raise

            except Exception as _round_err:
                _err_str = str(_round_err).lower()
                if "rate" in _err_str or "429" in _err_str or "too many" in _err_str:
                    logger.warning(
                        f"[ClaudeTools] Round {round_num + 1} hit 429 rate limit. "
                        "Raising immediately to trigger caller-side fallback."
                    )
                    raise
                logger.warning(f"[ClaudeTools] Round {round_num + 1} error: {_round_err}")
                raise

            total_input_tokens += response.usage.input_tokens
            total_output_tokens += response.usage.output_tokens

            # PERF: log Anthropic prompt-cache hit rate per round so we can verify
            # the ephemeral cache_control on the system prompt is actually being
            # reused across tool rounds. cache_read = $0.30/$1M (Sonnet) vs raw
            # $3/$1M, so a high read ratio means we are paying ~10x less per round.
            _cache_create = getattr(response.usage, "cache_creation_input_tokens", 0) or 0
            _cache_read = getattr(response.usage, "cache_read_input_tokens", 0) or 0
            if _cache_create or _cache_read:
                logger.info(
                    f"[ClaudeTools] Round {round_num + 1} cache: "
                    f"create={_cache_create} read={_cache_read} "
                    f"raw_in={response.usage.input_tokens} out={response.usage.output_tokens}"
                )

            # If Claude is done (no more tool calls), extract final text.
            if response.stop_reason == "end_turn":
                final_text = self._extract_text(response)
                latency = int((time.time() - start) * 1000)
                logger.info(
                    f"[ClaudeTools] Completed in {round_num + 1} round(s), "
                    f"{total_input_tokens}in/{total_output_tokens}out, {latency}ms"
                )
                return LLMResponse(
                    text=final_text,
                    provider=self.name,
                    model=self.model,
                    input_tokens=total_input_tokens,
                    output_tokens=total_output_tokens,
                    latency_ms=latency,
                    estimated_cost_usd=estimate_cost(
                        self.model, total_input_tokens, total_output_tokens
                    ),
                    truncated=False,
                    stop_reason="end_turn",
                    tool_rounds_used=round_num + 1,
                )

            # Claude wants to use tools — dispatch each tool_use block.
            if response.stop_reason == "tool_use":
                # Serialize Pydantic ContentBlock objects to plain dicts before re-sending.
                # Pydantic v2 only — anthropic SDK >=0.34 ships v2 models. Earlier .dict()
                # fallback removed: it raised on v2-only objects.
                serialized_content = []
                for block in response.content:
                    if hasattr(block, "model_dump"):
                        _dumped = block.model_dump()
                        _dumped.pop("parsed_output", None)
                        serialized_content.append(_dumped)
                    elif isinstance(block, dict):
                        serialized_content.append(block)
                    else:
                        serialized_content.append({"type": "text", "text": str(block)})

                messages.append({"role": "assistant", "content": serialized_content})

                # Build tool results for each tool_use block.
                tool_results = []
                for block in response.content:
                    if block.type == "tool_use":
                        logger.info(
                            f"[ClaudeTools] Round {round_num + 1}: "
                            f"calling {block.name}({json.dumps(block.input, ensure_ascii=False)[:200]})"
                        )
                        loop = asyncio.get_event_loop()
                        result_json = await loop.run_in_executor(
                            None, tool_dispatcher, block.name, block.input
                        )
                        tool_results.append(
                            {
                                "type": "tool_result",
                                "tool_use_id": block.id,
                                "content": result_json,
                            }
                        )

                messages.append({"role": "user", "content": tool_results})
                continue

            if response.stop_reason == "max_tokens":
                # 2026-04-22 v5 (BUG-A5): signal truncation via LLMResponse.truncated
                # so the caller can decide (retry with larger budget / WITHHELD /
                # partial-accept with doctor approval).
                final_text = self._extract_text(response)
                latency = int((time.time() - start) * 1000)
                logger.warning(
                    f"[ClaudeTools] max_tokens hit on round {round_num + 1} "
                    f"({total_output_tokens} output tokens). Setting truncated=True "
                    f"({len(final_text)} chars). Caller must handle partial output."
                )
                return LLMResponse(
                    text=final_text,
                    provider=self.name,
                    model=self.model,
                    input_tokens=total_input_tokens,
                    output_tokens=total_output_tokens,
                    latency_ms=latency,
                    estimated_cost_usd=estimate_cost(
                        self.model, total_input_tokens, total_output_tokens
                    ),
                    truncated=True,
                    stop_reason="max_tokens",
                    tool_rounds_used=round_num + 1,
                )

            # Unexpected stop_reason — return whatever text we have.
            logger.warning(f"[ClaudeTools] Unexpected stop_reason: {response.stop_reason}")
            final_text = self._extract_text(response)
            latency = int((time.time() - start) * 1000)
            return LLMResponse(
                text=final_text,
                provider=self.name,
                model=self.model,
                input_tokens=total_input_tokens,
                output_tokens=total_output_tokens,
                latency_ms=latency,
                estimated_cost_usd=estimate_cost(
                    self.model, total_input_tokens, total_output_tokens
                ),
            )

        # Exhausted max rounds.
        logger.error(f"[ClaudeTools] Exhausted {max_tool_rounds} tool rounds")

        latency = int((time.time() - start) * 1000)
        final_text = self._extract_text(response) if response is not None else ""

        if final_text and len(final_text) > _min_plan_chars:
            logger.info(
                f"[ClaudeTools] Exhausted rounds but got {len(final_text)} chars output — using it"
            )
            return LLMResponse(
                text=final_text,
                provider=self.name,
                model=self.model,
                input_tokens=total_input_tokens,
                output_tokens=total_output_tokens,
                latency_ms=latency,
                estimated_cost_usd=estimate_cost(
                    self.model, total_input_tokens, total_output_tokens
                ),
            )

        logger.warning(
            f"[ClaudeTools] Exhausted {max_tool_rounds} rounds with "
            f"only {len(final_text)} chars output. Raising to trigger caller-side fallback."
        )
        raise TimeoutError(
            f"tool_rounds_exhausted_{max_tool_rounds}_output_too_short_{len(final_text)}"
        )


class OpenAIProvider(BaseProvider):
    name = "openai"

    @property
    def model(self):
        return settings.OPENAI_GENERATION_MODEL

    def __init__(self):
        from openai import AsyncOpenAI

        # D4: no SDK-hidden retries; each physical request is ledgered.
        self.client = AsyncOpenAI(api_key=settings.OPENAI_API_KEY, max_retries=0)

    async def generate(
        self,
        prompt: str,
        max_tokens: int = 8192,
        images: list | None = None,
        model_override: str | None = None,
        temperature: float | None = None,
        *,
        system_instruction: str,
        disable_thinking: bool = False,
    ) -> LLMResponse:
        start = time.time()
        _model = model_override or self.model
        _sys = _purpose_instruction(system_instruction)
        _temp = (
            temperature
            if temperature is not None
            else float(getattr(settings, "LLM_TEMPERATURE", 0.0))
        )
        _timeout = float(getattr(settings, "LLM_TIMEOUT_OPENAI", 90))

        messages = [
            {"role": "system", "content": _sys},
            {"role": "user", "content": prompt},
        ]

        response = await asyncio.wait_for(
            # `max_completion_tokens`, not `max_tokens`: gpt-5.x rejects the
            # legacy field with HTTP 400 on EVERY call, which is how the
            # scheduled puzzle job reported "0 new cases, 0 errors" after all
            # three legs failed (audit G, D4).
            _ledgered("openai", _model, lambda: self.client.chat.completions.create(
                model=_model,
                messages=messages,
                max_completion_tokens=max_tokens,
                temperature=_temp,
            ), _openai_usage),
            timeout=_timeout,
        )

        latency = int((time.time() - start) * 1000)
        text = response.choices[0].message.content or ""
        usage = response.usage
        input_tokens = usage.prompt_tokens if usage else 0
        output_tokens = usage.completion_tokens if usage else 0

        cost = estimate_cost(_model, input_tokens, output_tokens)

        return LLMResponse(
            text=text,
            provider=self.name,
            model=_model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=latency,
            estimated_cost_usd=cost,
        )

    async def generate_with_tools(
        self,
        prompt: str,
        system_instruction: str,
        tools: list,
        tool_dispatcher,
        max_tokens: int = 8192,
        max_tool_rounds: int = 12,
        cumulative_timeout_override: float = 0,
    ) -> LLMResponse:
        """OpenAI Tool Use multi-turn loop. Maps Claude-style tools to OpenAI."""
        start = time.time()
        _model = self.model
        _sys = _purpose_instruction(system_instruction)
        _timeout = float(getattr(settings, "LLM_TIMEOUT_OPENAI", 90))
        _cumulative_timeout = cumulative_timeout_override or getattr(
            settings, "CLAUDE_TOOL_CUMULATIVE_TIMEOUT", 480
        )

        # Match ClaudeProvider behavior: 0 means "use settings default", not "literally 0 rounds".
        # Without this, hybrid-mode callers (no exercise pool) pass 0 and the loop exits after
        # one LLM call, raising tool_rounds_exhausted_0 even though tools were dispatched.
        if max_tool_rounds == 0:
            max_tool_rounds = getattr(settings, "CLAUDE_MAX_TOOL_ROUNDS", 12)

        # Map Claude tools to OpenAI tools
        openai_tools = []
        for t in tools:
            openai_tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t["description"],
                        "parameters": t["input_schema"],
                    },
                }
            )

        messages = [
            {"role": "system", "content": _sys},
            {"role": "user", "content": prompt},
        ]

        total_input_tokens = 0
        total_output_tokens = 0

        for round_num in range(max_tool_rounds + 1):
            _elapsed = time.time() - start
            if _elapsed > _cumulative_timeout:
                logger.warning(
                    f"[OpenAITools] Cumulative time {_elapsed:.0f}s > {_cumulative_timeout}s. Bailing."
                )
                raise TimeoutError(f"cumulative_tool_timeout_{_elapsed:.0f}s")

            try:
                response = await asyncio.wait_for(
                    _ledgered("openai", _model, lambda m=list(messages): self.client.chat.completions.create(
                        model=_model,
                        messages=m,
                        tools=openai_tools,
                        tool_choice="auto",
                        max_completion_tokens=max_tokens,
                        temperature=float(getattr(settings, "LLM_TEMPERATURE", 0.0)),
                    ), _openai_usage),
                    timeout=_timeout,
                )
            except asyncio.TimeoutError:
                logger.warning(f"[OpenAITools] Round {round_num + 1} timed out ({_timeout:.0f}s)")
                raise
            except Exception as e:
                logger.warning(f"[OpenAITools] Round {round_num + 1} failed: {e}")
                raise

            usage = response.usage
            total_input_tokens += usage.prompt_tokens if usage else 0
            total_output_tokens += usage.completion_tokens if usage else 0

            msg = response.choices[0].message

            # Re-sending the Pydantic message object on the next round triggers
            # `argument 'by_alias': 'NoneType' object cannot be converted to PyBool`
            # inside the SDK's serializer. Convert to a plain dict with only the
            # fields the API accepts on assistant turns.
            _assistant_msg: dict[str, Any] = {
                "role": "assistant",
                "content": msg.content,
            }
            if msg.tool_calls:
                _assistant_msg["tool_calls"] = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments,
                        },
                    }
                    for tc in msg.tool_calls
                ]
            messages.append(_assistant_msg)

            if not msg.tool_calls:
                # No more tools, we're done
                latency = int((time.time() - start) * 1000)
                cost = estimate_cost(_model, total_input_tokens, total_output_tokens)
                return LLMResponse(
                    text=msg.content or "",
                    provider=self.name,
                    model=_model,
                    input_tokens=total_input_tokens,
                    output_tokens=total_output_tokens,
                    latency_ms=latency,
                    estimated_cost_usd=cost,
                    tool_rounds_used=round_num + 1,
                )

            # Process tool calls
            for tool_call in msg.tool_calls:
                func_name = tool_call.function.name
                func_args = json.loads(tool_call.function.arguments)
                logger.info(
                    f"[OpenAITools] Round {round_num + 1}: calling {func_name}({tool_call.function.arguments[:200]})"
                )

                loop = asyncio.get_event_loop()
                result_json = await loop.run_in_executor(
                    None, tool_dispatcher, func_name, func_args
                )

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_call.id,
                        "name": func_name,
                        "content": result_json,
                    }
                )

        raise TimeoutError(f"tool_rounds_exhausted_{max_tool_rounds}")


class GeminiProvider(BaseProvider):
    name = "gemini"

    @property
    def model(self):
        return settings.GEMINI_GENERATION_MODEL

    def __init__(self):
        from google import genai

        self.client = genai.Client(api_key=settings.GOOGLE_GEMINI_API_KEY)

    async def generate(
        self,
        prompt: str,
        max_tokens: int = 8192,
        images: list | None = None,
        model_override: str | None = None,
        temperature: float | None = None,
        *,
        system_instruction: str,
        disable_thinking: bool = False,
    ) -> LLMResponse:
        start = time.time()
        _model = model_override or self.model
        _sys = _purpose_instruction(system_instruction)
        _temp = (
            temperature
            if temperature is not None
            else float(getattr(settings, "LLM_TEMPERATURE", 0.0))
        )
        _timeout = float(getattr(settings, "LLM_TIMEOUT_GEMINI", 90))
        from google.genai import types as genai_types

        config = genai_types.GenerateContentConfig(
            system_instruction=_sys,
            max_output_tokens=max_tokens,
            temperature=_temp,
        )

        loop = asyncio.get_event_loop()
        response = await asyncio.wait_for(
            _ledgered("gemini", _model, lambda: loop.run_in_executor(
                None,
                lambda: self.client.models.generate_content(
                    model=_model,
                    contents=prompt,
                    config=config,
                ),
            ), _gemini_usage),
            timeout=_timeout,
        )

        latency = int((time.time() - start) * 1000)
        text = response.text or ""
        # Token counts from usage_metadata if available
        usage = getattr(response, "usage_metadata", None)
        input_tokens = getattr(usage, "prompt_token_count", 0) or 0
        output_tokens = getattr(usage, "candidates_token_count", 0) or 0
        cost = estimate_cost(_model, input_tokens, output_tokens)

        return LLMResponse(
            text=text,
            provider=self.name,
            model=_model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=latency,
            estimated_cost_usd=cost,
        )

    async def generate_with_tools(
        self,
        prompt: str,
        system_instruction: str,
        tools: list,
        tool_dispatcher,
        max_tokens: int = 8192,
        max_tool_rounds: int = 0,
        cumulative_timeout_override: float = 0,
    ) -> LLMResponse:
        """Gemini function-calling multi-turn loop.

        Maps Anthropic-style tool definitions ({name, description, input_schema})
        to Gemini ``FunctionDeclaration``. Loops while the model emits
        ``function_call`` parts; dispatches each call via ``tool_dispatcher``
        and feeds the result back as a ``function_response`` part.

        Quality caveat: Gemini failover is intended for emergency capacity loss.
        Plan generation expects Anthropic-grade tool reasoning; if Claude AND
        OpenAI are unreachable, accept lower quality and increase doctor review.
        """
        from google.genai import types as genai_types

        start = time.time()
        _model = self.model
        _sys = _purpose_instruction(system_instruction)
        _temp = float(getattr(settings, "LLM_TEMPERATURE", 0.0))
        _round_timeout = float(getattr(settings, "LLM_TIMEOUT_GEMINI", 90))
        _cumulative_timeout = cumulative_timeout_override or float(
            getattr(settings, "CLAUDE_TOOL_CUMULATIVE_TIMEOUT", 480)
        )
        if max_tool_rounds == 0:
            max_tool_rounds = int(getattr(settings, "CLAUDE_MAX_TOOL_ROUNDS", 8))

        # Map Anthropic tool list -> Gemini function declarations.
        function_decls = []
        for t in tools:
            function_decls.append(
                genai_types.FunctionDeclaration(
                    name=t["name"],
                    description=t.get("description", ""),
                    parameters=t.get("input_schema") or {},
                )
            )
        gemini_tools = [genai_types.Tool(function_declarations=function_decls)]
        config = genai_types.GenerateContentConfig(
            system_instruction=_sys,
            max_output_tokens=max_tokens,
            temperature=_temp,
            tools=gemini_tools,
        )

        # Maintain Gemini-style content history.
        contents: list = [
            genai_types.Content(
                role="user",
                parts=[genai_types.Part(text=prompt)],
            )
        ]

        total_input_tokens = 0
        total_output_tokens = 0

        for round_num in range(max_tool_rounds + 1):
            _elapsed = time.time() - start
            if _elapsed > _cumulative_timeout:
                logger.warning(
                    f"[GeminiTools] Cumulative time {_elapsed:.0f}s > "
                    f"{_cumulative_timeout}s. Bailing."
                )
                raise TimeoutError(f"cumulative_tool_timeout_{_elapsed:.0f}s")

            loop = asyncio.get_event_loop()
            try:
                response = await asyncio.wait_for(
                    _ledgered("gemini", _model, lambda c=list(contents): loop.run_in_executor(
                        None,
                        lambda: self.client.models.generate_content(
                            model=_model,
                            contents=c,
                            config=config,
                        ),
                    ), _gemini_usage),
                    timeout=_round_timeout,
                )
            except asyncio.TimeoutError:
                logger.warning(
                    f"[GeminiTools] Round {round_num + 1} timed out ({_round_timeout:.0f}s)"
                )
                raise

            usage = getattr(response, "usage_metadata", None)
            total_input_tokens += getattr(usage, "prompt_token_count", 0) or 0
            total_output_tokens += getattr(usage, "candidates_token_count", 0) or 0

            candidate = (response.candidates or [None])[0]
            if candidate is None or candidate.content is None:
                # No content — abort with whatever we have.
                latency = int((time.time() - start) * 1000)
                return LLMResponse(
                    text=response.text or "",
                    provider=self.name,
                    model=_model,
                    input_tokens=total_input_tokens,
                    output_tokens=total_output_tokens,
                    latency_ms=latency,
                    estimated_cost_usd=estimate_cost(
                        _model, total_input_tokens, total_output_tokens
                    ),
                    tool_rounds_used=round_num + 1,
                )

            # Append assistant turn to history (model_role).
            contents.append(candidate.content)

            parts = candidate.content.parts or []
            function_calls = [p for p in parts if getattr(p, "function_call", None)]
            text_parts = [getattr(p, "text", "") for p in parts if getattr(p, "text", None)]

            if not function_calls:
                # Final text turn.
                final_text = "".join(text_parts) or (response.text or "")
                latency = int((time.time() - start) * 1000)
                return LLMResponse(
                    text=final_text,
                    provider=self.name,
                    model=_model,
                    input_tokens=total_input_tokens,
                    output_tokens=total_output_tokens,
                    latency_ms=latency,
                    estimated_cost_usd=estimate_cost(
                        _model, total_input_tokens, total_output_tokens
                    ),
                    tool_rounds_used=round_num + 1,
                )

            # Dispatch each function call and append a function_response part.
            response_parts = []
            for part in function_calls:
                fc = part.function_call
                fn_name = fc.name
                fn_args = dict(fc.args) if fc.args else {}
                logger.info(
                    f"[GeminiTools] Round {round_num + 1}: "
                    f"calling {fn_name}({json.dumps(fn_args, ensure_ascii=False)[:200]})"
                )
                result_json = await loop.run_in_executor(None, tool_dispatcher, fn_name, fn_args)
                try:
                    result_payload = json.loads(result_json)
                    if not isinstance(result_payload, dict):
                        result_payload = {"result": result_payload}
                except (TypeError, ValueError):
                    result_payload = {"result": str(result_json)}
                response_parts.append(
                    genai_types.Part.from_function_response(
                        name=fn_name,
                        response=result_payload,
                    )
                )

            contents.append(genai_types.Content(role="user", parts=response_parts))

        raise TimeoutError(f"tool_rounds_exhausted_{max_tool_rounds}")


# ============================================================================
# LLM ROUTER (multi-provider with failover)
# ============================================================================


class LLMRouter:
    """Multi-provider LLM router with priority failover.

    Provider priority order:
      1. Claude (Anthropic) — primary, highest medical accuracy
      2. OpenAI GPT-4.1 — first failover (requires OPENAI_API_KEY)
      3. Google Gemini — second failover (requires GOOGLE_GEMINI_API_KEY)

    Each provider has an independent Redis-persistent circuit breaker. When a
    provider's breaker is open, it is skipped and the next provider is tried.
    When all providers are exhausted, the router raises so callers can fall back
    to the deterministic plan builder.

    Note: generate_with_tools is Claude-only (tool use is Claude-specific).
    """

    def __init__(self):
        self._providers: list[BaseProvider] = []

        # Redis-persistent circuit breaker so state survives restarts.
        # Falls back to in-memory when Redis is unavailable.
        from app.services.circuit_breaker import (
            RedisCircuitBreaker,
            get_redis_client_for_cb,
        )

        self._breakers: dict[str, RedisCircuitBreaker] = {}
        self._cb_redis_client = get_redis_client_for_cb()

        self._total_calls = 0
        self._total_cost = 0.0

        if settings.ANTHROPIC_API_KEY:
            try:
                self._providers.append(ClaudeProvider())
                self._breakers["claude"] = RedisCircuitBreaker(
                    provider_name="claude",
                    threshold=3,
                    cooldown_seconds=120,
                    redis_client=self._cb_redis_client,
                )
                logger.info("[LLMRouter] Registered provider: claude (primary #1)")
            except Exception as e:
                logger.warning(f"[LLMRouter] Failed to init claude: {e}")

        if settings.OPENAI_API_KEY:
            try:
                self._providers.append(OpenAIProvider())
                self._breakers["openai"] = RedisCircuitBreaker(
                    provider_name="openai",
                    threshold=3,
                    cooldown_seconds=120,
                    redis_client=self._cb_redis_client,
                )
                logger.info("[LLMRouter] Registered provider: openai (failover #2)")
            except Exception as e:
                logger.warning(f"[LLMRouter] Failed to init openai: {e}")

        if settings.GOOGLE_GEMINI_API_KEY:
            try:
                self._providers.append(GeminiProvider())
                self._breakers["gemini"] = RedisCircuitBreaker(
                    provider_name="gemini",
                    threshold=3,
                    cooldown_seconds=120,
                    redis_client=self._cb_redis_client,
                )
                logger.info("[LLMRouter] Registered provider: gemini (failover #3)")
            except Exception as e:
                logger.warning(f"[LLMRouter] Failed to init gemini: {e}")

        if not self._providers:
            logger.error(
                "[LLMRouter] No LLM providers configured! "
                "Set ANTHROPIC_API_KEY (primary), OPENAI_API_KEY or GOOGLE_GEMINI_API_KEY (fallback)."
            )

    @property
    def available_providers(self) -> list[str]:
        return [p.name for p in self._providers]

    @property
    def stats(self) -> dict:
        return {
            "providers": self.available_providers,
            "total_calls": self._total_calls,
            "total_cost_usd": round(self._total_cost, 4),
            "circuit_breakers": {name: cb.get_status() for name, cb in self._breakers.items()},
        }

    async def generate_subtask(self, *args, **kwargs) -> LLMResponse:
        """Generate for a NON-PLAN sub-task on the cheaper LLM_SUBTASK_MODEL tier.

        Patient-education, board-prep, support, news, synthetic-case and
        translation-backfill calls are not the clinical plan-generation path
        (that runs on PLAN_V2_MODEL via the plan_v2 provider), so they must not
        pay the Opus output premium. This wrapper injects settings.LLM_SUBTASK_MODEL
        as the model_override in ONE place, so a new sub-task can never silently
        default back to the Opus plan model. An explicit model_override passed by
        the caller still wins (setdefault).

        It ALSO records the call's token/cost spend to llm_usage_logs, so the
        background workload is no longer invisible to the admin cost dashboards
        and the daily cost-alert job (which previously read an empty table and
        could not fire). The write runs on its OWN short-lived DB session in a
        worker thread — it never touches the caller's transaction and never
        blocks the event loop — and is fully guarded, so cost telemetry can never
        break a sub-task.
        """
        kwargs.setdefault("model_override", settings.LLM_SUBTASK_MODEL)
        # Popped, NOT forwarded: `generate` accepts **kwargs and would swallow
        # these silently, so they must not reach it. They exist only to attribute
        # the spend row.
        clinic_id = kwargs.pop("clinic_id", None)
        patient_id = kwargs.pop("patient_id", None)
        # D4: every physical request of this sub-task is ledgered BEFORE it is
        # sent (llm_usage_ledger), failed attempts included, under this
        # attribution. The single post-hoc row written after success is gone:
        # it missed every failed or retried request and would now double count.
        from app.services.llm_usage_ledger import attribution

        with attribution(endpoint="subtask", clinic_id=clinic_id, patient_id=patient_id):
            return await self.generate(*args, **kwargs)

    async def generate(
        self,
        prompt: str,
        max_tokens: int = 8192,
        max_retries: int = 1,
        images: list = None,
        temperature: float = None,
        model_override: str | None = None,
        *,
        system_instruction: str,
        disable_thinking: bool = False,
        **kwargs,
    ) -> LLMResponse:
        """Generate a Claude completion with transient-error retries.

        There is no failover to another provider — Claude is the only target.
        Non-transient errors short-circuit the retry loop.

        model_override: Claude-only model ID override (e.g. Haiku for lightweight
            PreFlight classification). When unset, uses settings.CLAUDE_MODEL.
        system_instruction: The caller's own purpose-specific system prompt.
            Required; refused before any provider request when missing or blank.
        disable_thinking: Pass-through to provider.generate(). Disables extended
            thinking for this specific call (e.g. safety-floor Phase 0 plans).
        """
        # Refused before any provider request: there is no default instruction.
        _purpose_instruction(system_instruction)
        errors: list[str] = []
        self._total_calls += 1

        if not self._providers:
            raise Exception(
                "No LLM providers configured (missing ANTHROPIC_API_KEY / OPENAI_API_KEY / GOOGLE_GEMINI_API_KEY)"
            )

        last_exc: BaseException | None = None

        for provider in self._providers:
            breaker = self._breakers.get(provider.name)

            if breaker and breaker.is_open:
                logger.warning(
                    f"[LLMRouter] {provider.name} circuit breaker OPEN - trying next provider"
                )
                errors.append(f"{provider.name}: circuit breaker open")
                continue

            for attempt in range(max_retries + 1):
                try:
                    logger.info(
                        f"[LLMRouter] Trying {provider.name} (attempt {attempt + 1}/{max_retries + 1})"
                    )
                    response = await provider.generate(
                        prompt,
                        max_tokens,
                        images=images,
                        model_override=(model_override if provider.name == "claude" else None),
                        temperature=temperature,
                        system_instruction=system_instruction,
                        disable_thinking=disable_thinking,
                    )

                    if breaker:
                        breaker.record_success()
                    self._total_cost += response.estimated_cost_usd

                    if provider.name != "claude":
                        logger.warning(
                            f"[LLMRouter] FAILOVER: using {provider.name} because Claude was unavailable. "
                            f"Medical accuracy may differ from Claude Opus baseline."
                        )

                    logger.info(
                        f"[LLMRouter] SUCCESS via {provider.name}: "
                        f"{response.input_tokens}in/{response.output_tokens}out, "
                        f"{response.latency_ms}ms, ${response.estimated_cost_usd:.4f}"
                    )
                    return response

                except Exception as e:
                    last_exc = e
                    err_msg = f"{provider.name} attempt {attempt + 1}: {str(e)[:200]}"
                    errors.append(err_msg)
                    logger.warning(f"[LLMRouter] {err_msg}")

                    if attempt < max_retries:
                        if not should_retry(e):
                            _klass = classify_error(e).value
                            logger.warning(
                                f"[LLMRouter] {_klass} error on {provider.name}, skipping retries"
                            )
                            break
                        await _backoff_delay(attempt)

            # Record breaker failure after exhausting retries for this provider.
            # DURABLE FIX (2026-04-22): only count genuine provider-health failures,
            # not request-side defects (400/401/403/404) which are caller bugs.
            if breaker and last_exc is not None and should_count_for_breaker(last_exc):
                breaker.record_failure()
            elif breaker and last_exc is not None:
                logger.info(
                    "[LLMRouter] Skipping breaker increment for %s — %s error",
                    provider.name,
                    classify_error(last_exc).value,
                )

            logger.warning(
                f"[LLMRouter] {provider.name} exhausted, trying next provider if available"
            )

        logger.error(
            f"[LLMRouter] All providers exhausted after trying: "
            f"{[p.name for p in self._providers]}. Errors: {'; '.join(errors[-6:])}"
        )
        raise Exception(
            f"All LLM providers failed. "
            f"Tried: {[p.name for p in self._providers]}. "
            f"Errors: {'; '.join(errors[-4:])}"
        )

    async def generate_with_tools(
        self,
        prompt: str,
        system_instruction: str,
        tools: list,
        tool_dispatcher,
        max_tokens: int = 8192,
        max_retries: int = 1,
        max_tool_rounds: int = 0,
        cumulative_timeout_override: float = 0,
    ) -> LLMResponse:
        """Multi-provider tool-use generation with priority failover."""
        self._total_calls += 1
        errors: list[str] = []
        last_exc: BaseException | None = None

        for provider in self._providers:
            # Skip providers that don't support tools (e.g. Gemini if not implemented yet)
            if not hasattr(provider, "generate_with_tools"):
                continue

            breaker = self._breakers.get(provider.name)
            if breaker and breaker.is_open:
                logger.warning(
                    f"[LLMRouter] {provider.name} circuit breaker OPEN — skipping tool-use"
                )
                errors.append(f"{provider.name}: breaker open")
                continue

            for attempt in range(max_retries + 1):
                try:
                    logger.info(
                        f"[LLMRouter] Trying {provider.name} with tools "
                        f"(attempt {attempt + 1}/{max_retries + 1})"
                    )

                    response = await provider.generate_with_tools(
                        prompt=prompt,
                        system_instruction=system_instruction,
                        tools=tools,
                        tool_dispatcher=tool_dispatcher,
                        max_tokens=max_tokens,
                        max_tool_rounds=max_tool_rounds,
                        cumulative_timeout_override=cumulative_timeout_override,
                    )

                    if breaker:
                        breaker.record_success()
                    self._total_cost += response.estimated_cost_usd

                    if provider.name != "claude":
                        logger.warning(
                            f"[LLMRouter] TOOL FAILOVER: using {provider.name} because Claude was unavailable."
                        )

                    logger.info(
                        f"[LLMRouter] SUCCESS via {provider.name}+tools: "
                        f"{response.input_tokens}in/{response.output_tokens}out, "
                        f"{response.latency_ms}ms, ${response.estimated_cost_usd:.4f}"
                    )
                    return response

                except Exception as e:
                    last_exc = e
                    err_msg = f"{provider.name} tools attempt {attempt + 1}: {str(e)[:200]}"
                    errors.append(err_msg)
                    logger.warning(f"[LLMRouter] {err_msg}")

                    if attempt < max_retries:
                        if not should_retry(e):
                            break
                        await _backoff_delay(attempt)

            if breaker and last_exc is not None and should_count_for_breaker(last_exc):
                breaker.record_failure()

        # If we reach here, all providers failed
        logger.error(
            f"[LLMRouter] All tool-use providers exhausted. Errors: {'; '.join(errors[-4:])}"
        )
        raise ToolExhaustedError(
            f"All LLM providers failed for tool-use. Errors: {'; '.join(errors[-2:])}"
        )


# ============================================================================
# SINGLETON
# ============================================================================

import threading

_router_instance: LLMRouter | None = None
_router_lock = threading.Lock()


def get_llm_router() -> LLMRouter:
    """Thread-safe singleton. Double-checked locking pattern."""
    global _router_instance
    if _router_instance is None:
        with _router_lock:
            if _router_instance is None:
                _router_instance = LLMRouter()
    return _router_instance
