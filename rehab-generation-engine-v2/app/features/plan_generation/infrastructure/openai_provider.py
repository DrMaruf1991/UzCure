"""OpenAI Responses API adapter with strict Structured Outputs.

The application supplies an explicit patient-complexity route; this adapter maps
that route to Luna, Terra, or Sol and returns one schema-validated JSON object.
The provider is primary in production configuration, while the factory can still
place it elsewhere in a tested provider fallback chain.
"""

from __future__ import annotations

from app.features.plan_generation.infrastructure import real_api_gate
import asyncio
import hashlib
import json
import logging
import math
import time
from dataclasses import replace
from typing import Any

import openai as _openai
from openai import AsyncOpenAI
from jsonschema import Draft202012Validator

from app.core.config import get_settings
from app.features.plan_generation.application.ports import (
    LLMProvider,
    LLMRequest,
    LLMResponse,
)
from app.features.plan_generation.application.context_estimator import (
    estimate as _estimate_context,
)
from app.features.plan_generation.domain.errors import (
    ContextOverflowError,
    DegenerateOutputError,
    LLMPostprocessingError,
    ToolCallMissingError,
)
from app.features.plan_generation.infrastructure.llm_pricing import (
    INPUT_INCLUDES_CACHED_AND_WRITES,
    TokenRates,
    estimate_cost as _shared_estimate_cost,
    rates_or_default,
)

from app.features.plan_generation.infrastructure.provider_observation import ProviderObservation

logger = logging.getLogger(__name__)


# Per-million-token pricing (USD). The third column is the CACHED-INPUT rate,
# the one this table did not have: `usage.input_tokens` counts cache reads
# (`cached_prompt_tokens` below), so with no column for them every cache read
# was billed at the full input rate. Over the eight recorded generations of
# 2026-09-03 that is 48.7% of all input tokens and up to USD 0.302 of the
# reported USD 1.357 per job.
#
# GPT5.6 rates verified 2026-09-06 against the official model pages:
# https://developers.openai.com/api/docs/models/gpt-5.6-luna
# https://developers.openai.com/api/docs/models/gpt-5.6-terra
# https://developers.openai.com/api/docs/models/gpt-5.6-sol
# Older/unknown cached rates remain unsupplied and explicitly warn. Cache-write
# rates are recorded. Read cache_write_tokens when reported; never infer cache
# writes from uncached input. Both cache classes are included in input_tokens.
_OPENAI_PRICING: dict[str, TokenRates] = {
    # model_id: input, output, cached_input, cache_write (USD per million)
    # Official GPT-6 Sol model/pricing pages verified 2026-09-24.
    "gpt-6-sol": TokenRates(2.0, 10.0, 0.20, 2.5),
    "gpt-5.6-sol": TokenRates(4.0, 20.0, 0.40, 5.0),
    "gpt-5.6": TokenRates(4.0, 20.0, 0.40, 5.0),
    "gpt-5.6-terra": TokenRates(2.0, 12.0, 0.20, 2.5),
    "gpt-5.6-luna": TokenRates(0.20, 1.20, 0.02, 0.25),
    # Database-configured live primary; official model page checked 2026-09-08.
    # https://developers.openai.com/api/docs/models/gpt-5.5
    "gpt-5.5": TokenRates(5.0, 30.0, 0.50),
    "gpt-5.4": TokenRates(5.0, 20.0, None),
    "gpt-5": TokenRates(5.0, 20.0, None),
    "gpt-4.1": TokenRates(2.0, 8.0, None),
    "gpt-4o": TokenRates(2.5, 10.0, None),
    "gpt-4o-mini": TokenRates(0.15, 0.60, None),
}
_DEFAULT_OPENAI_PRICING = TokenRates(5.0, 20.0, None)
_LONG_CONTEXT_PRICING_MODELS = frozenset(
    {"gpt-6-sol", "gpt-5.6-sol", "gpt-5.6", "gpt-5.6-terra", "gpt-5.6-luna", "gpt-5.5"}
)


def pricing_coverage(models: list[str]) -> dict[str, bool]:
    """Which of the given model ids have an EXPLICIT pricing row. A model costed
    from `_DEFAULT_OPENAI_PRICING` is a silent estimate: production's authoring
    model `gpt-5.5` ran for weeks on the default with zero warnings (audit G)."""
    return {m: (m in _OPENAI_PRICING) for m in models if m}


def routing_models() -> dict[str, str]:
    return dict(_ROUTING_MODELS)


_WRAPPER_KEYS = ("plan", "rehabilitation_plan", "rehabilitationPlan", "data")


# Responses counts hidden reasoning against `max_output_tokens`, while the
# provider-neutral request contract describes the application's output allowance.
# Reserve one allowance again for reasoning BEFORE starting the call.  Do not
# restart an incomplete clinical generation: a restart discards all completed
# reasoning and competes inside the original wall-clock deadline.  Actual-token
# billing means this higher ceiling is not a spend target.
_MIN_RESPONSES_OUTPUT_TOKENS = 1024


def reserved_input_tokens(estimated: int) -> int:
    """The input a call reserves: the engine's own count of the request it sends.

    Measured on preview (191 completed calls, every stage, 2026-10-07): billed
    input was at most 0.986 of this count (clinical verify; translations at most
    0.911). A former margin (x1.1 + 1,024) reserved ~74k tokens nobody was billed
    for across one plan's presentation calls. A call billed above its reservation
    is logged (input_reservation_exceeded)."""
    return int(estimated)
# OUR CAP, NOT THE MODEL'S -- and it was half the real one.
#
# `_responses_total_output_budget` returns min(visible*2, this), so this value
# is the hard reasoning-inclusive ceiling for every OpenAI call the pipeline
# makes. Production reported "exhausted its reasoning-inclusive 32768-token
# ceiling for 'verify_clinical_claims'" and that number is THIS CONSTANT, which
# is why raising the per-stage output budgets changed nothing: line 107 clamped
# every one of them straight back here.
#
# Measured against the live API on 2026-09-02 with the production key, both
# models the router uses:
#     gpt-5.5      max_output_tokens=32768 -> ACCEPTED status=completed
#     gpt-5.5      max_output_tokens=65536 -> ACCEPTED status=completed
#     gpt-5.6-sol  max_output_tokens=32768 -> ACCEPTED status=completed
#     gpt-5.6-sol  max_output_tokens=65536 -> ACCEPTED status=completed
#
# Raised to the measured capability. This is a ceiling, not a request: a stage
# still asks for its own routed budget and pays only for what it emits, so
# nothing gets more expensive by default -- the stages that were being cut off
# simply stop being cut off.
_MAX_RESPONSES_OUTPUT_TOKENS = 65536
# THE WIRE CAP THE PIPELINE ACTUALLY USES. The model accepts 65,536, and that
# is exactly the problem: a reasoning-inclusive window that large lets one
# verification call run 960 s and bill 40k tokens before it dies (audit A-F7,
# C-C7). Every stage's visible cap is <=12,288 after the 2026-09-03 route
# tables, so doubling for reasoning never needs more than this. The floor
# above is 1,024, not 8,192: a 512-token targeting answer was given a
# 16,384-token reasoning trap and killed job adb4b3b2.
_WIRE_OUTPUT_CAP = 24576
_ROUTING_MODELS = {
    "economy": "gpt-5.6-luna",
    "balanced": "gpt-5.6-terra",
    "frontier": "gpt-5.6-sol",
}


def _effective_deadline_s(request_deadline_s: float | None, ceiling_s: float) -> float:
    """The wall-clock budget for ONE provider call: min(request, ceiling).

    `LLMRequest.deadline_s` is computed per call by the use case — a short grace
    on the thinking/auto-tool attempt so a stalled generation cuts over early,
    the full budget on the forced-tool recovery. A request may TIGHTEN the
    deadline; it may never exceed the provider's configured ceiling.

    This existed only in the (since deleted) Anthropic adapter. The other
    providers passed their own static client timeout and ignored the request, so the pipeline's
    derived budget (660s for claude-opus-4-8) was silently overridden by whatever
    constant the provider happened to carry. LIVE-CONFIRMED 2026-07-26: a uz-cyrl
    plan failed at 301.8s and 303.0s — exactly LLM_TIMEOUT_OPENAI — while en/ru/uz
    finished in 206-235s on identical input. The doctor was told the AI service
    was unavailable; it was this cap.
    """
    if request_deadline_s is None:
        return float(ceiling_s)
    return float(min(float(request_deadline_s), float(ceiling_s)))


def _responses_total_output_budget(application_output_tokens: int) -> int:
    """Translate visible-output allowance to Responses' reasoning-inclusive limit."""

    visible_budget = max(application_output_tokens, _MIN_RESPONSES_OUTPUT_TOKENS)
    return min(visible_budget * 2, _WIRE_OUTPUT_CAP, _MAX_RESPONSES_OUTPUT_TOKENS)


class OpenAILLMProvider(LLMProvider):
    """Plan-generation LLM provider over OpenAI Responses.

    Implements the provider-neutral `LLMProvider` port.
    """

    # The output-budget field name, overridable per provider.
    #
    # OpenAI reasoning models (gpt-5.x) REQUIRE `max_completion_tokens` and reject
    # the legacy `max_tokens`. DeepSeek's OpenAI-compatible API is the exact
    # opposite: it knows only `max_tokens`, and it does not error on the unknown
    # field — it silently ignores it and applies its own 8192 default.
    #
    # Proven against the live DeepSeek account 2026-07-27, same model, same
    # prompt, same value, only the field name changed:
    #
    #     max_completion_tokens=32000 -> completion_tokens=8192  finish=length
    #     max_tokens=32000            -> completion_tokens=17000 finish=stop
    #
    # So every output budget this platform ever set for DeepSeek was discarded
    # before it left the wire, and the model was capped at 8192 regardless. That
    # is what production reported as `phases: truncated after retry
    # (out_tokens=8193,8192)` — the retry raised a number the API never read.
    #
    # A subclass that shares a transport but not its parameter dialect must state
    # the difference, exactly as `_cost_for` does for pricing. Hardcoding this
    # field was a silent failure by construction: valid request, HTTP 200,
    # plausible output, wrong ceiling, no error anywhere.
    _max_tokens_param: str = "max_completion_tokens"

    def __init__(
        self,
        *,
        client: AsyncOpenAI | None = None,
        model: str | None = None,
        api_key: str | None = None,
        timeout_seconds: int | None = None,
        author_fast_enabled: bool | None = None,
        rehab_fast_enabled: bool | None = None,
        rehab_author_model: str | None = None,
    ) -> None:
        settings = get_settings()
        self._rehab_author_model = settings.OPENAI_REHAB_AUTHOR_MODEL if rehab_author_model is None else rehab_author_model
        if self._rehab_author_model not in {"", "gpt-6-sol"}:
            raise ValueError("Unsupported rehabilitation author model")
        self._author_fast_enabled = (
            settings.OPENAI_REHAB_AUTHOR_FAST_ENABLED
            if author_fast_enabled is None
            else author_fast_enabled
        )
        self._rehab_fast_enabled = (
            settings.OPENAI_REHAB_FAST_ENABLED if rehab_fast_enabled is None else rehab_fast_enabled
        )
        # Admin-supplied key (from `llm_provider_configs.api_key_encrypted`)
        # wins; fall back to env for the bootstrap path.
        resolved_key = api_key or settings.OPENAI_API_KEY
        if not resolved_key:
            raise RuntimeError("OPENAI_API_KEY is not configured")
        # max_retries=0: retries are owned by the application (use-case budget +
        # cooldown guard), not stacked invisibly inside the SDK. Consistent with the
        # Anthropic provider.
        self._client = client or AsyncOpenAI(
            api_key=resolved_key,
            max_retries=0,
        )
        self._model = model or settings.OPENAI_GENERATION_MODEL
        # The ceiling of one request is the attempt deadline (decision D-1);
        # LLM_TIMEOUT_OPENAI may only lower it (routed_leaf_ceiling_seconds).
        if timeout_seconds is None:
            from app.features.plan_generation.application.dispatch_budget import (
                routed_leaf_ceiling_seconds,
            )

            timeout_seconds = routed_leaf_ceiling_seconds()
        self._timeout = float(timeout_seconds)

    def routed_models(self) -> list[str]:
        """Every model a routed request can run, in tier order.

        This is the model identity of the engine: each request carries a
        routing tier (candidate_budget `_BASE`), mapped by `_ROUTING_MODELS`;
        the authoring stage may be pinned by OPENAI_REHAB_AUTHOR_MODEL.
        `self._model` (a row's default_model or OPENAI_GENERATION_MODEL) runs
        only for a request without a known tier, which the engine never sends.
        """
        models = list(dict.fromkeys(_ROUTING_MODELS.values()))
        if self._rehab_author_model and self._rehab_author_model not in models:
            models.append(self._rehab_author_model)
        return models

    def authoring_model(self) -> str:
        """The largest model the authoring stage can be routed to (LM-19).

        A pinned author model wins; otherwise a complex case steps authoring to
        the frontier tier (candidate_budget.budget_for). The job lease is sized
        for this model, never for a configured default no stage runs.
        """
        return self._rehab_author_model or _ROUTING_MODELS["frontier"]

    def provider_contract(self) -> dict[str, Any]:
        """Vendor, tier routes and pricing coverage of every routed model (/health)."""
        return {
            "provider": "openai",
            "routing_models": routing_models(),
            "pricing_covers": pricing_coverage(self.routed_models()),
        }

    async def preflight(self) -> dict[str, Any]:
        """Validate the key and EVERY routed model, without buying an answer.

        WHAT IT ASKS. Does this key authenticate, and does each model the router
        can send a request to resolve on this account? Both are answered by the
        model-metadata endpoint (`GET /v1/models/{model}`), which bills nothing.

        WHY NOT A ONE-TOKEN COMPLETION (CF-2, LM-19). The previous check sent a
        paid `chat.completions.create` to `self._model` - OPENAI_GENERATION_MODEL,
        gpt-5.4 - a model no routed stage runs, so it validated the wrong model,
        missed the three that do run, and its spend reached no ledger (a boot has
        no job to book it under). The metadata check covers every routed model,
        costs nothing, and therefore needs no ledger.

        Deterministic errors (bad key, a routed model missing on the account,
        malformed request) are ``transient=False`` and block boot; upstream
        wobble (rate limit, 5xx, timeout, connection) is ``transient=True`` and
        does not. An unfunded account is reported by the first generation call
        (`account_unavailable`, never retried), not by a paid boot ping.
        """
        started = time.monotonic()
        models = self.routed_models()
        base: dict[str, Any] = {"provider": "openai", "model": ",".join(models)}

        def done(ok: bool, transient: bool, error_type: str | None, message: str) -> dict[str, Any]:
            return {
                **base,
                "ok": ok,
                "transient": transient,
                "error_type": error_type,
                "message": message[:300] if message else "",
                "latency_ms": int((time.monotonic() - started) * 1000),
            }

        try:
            import openai as _openai
        except Exception as e:  # noqa: BLE001 — SDK import problems are not config errors
            return done(False, True, "sdk_unavailable", str(e))

        try:
            from app.features.plan_generation.settings import get_plan_v2_settings

            timeout_s = float(get_plan_v2_settings().PLAN_V2_PREFLIGHT_TIMEOUT_SECONDS)
        except Exception:  # noqa: BLE001 — never let a settings problem block boot
            timeout_s = 20.0

        real_api_gate.check("openai", "preflight")
        client = self._client.with_options(timeout=timeout_s, max_retries=0)
        model = ""
        try:
            for model in models:
                await client.models.retrieve(model)
            return done(True, False, None, "ok")
        except (_openai.AuthenticationError, _openai.PermissionDeniedError) as e:
            # 401/403 — bad, revoked, or insufficient-permission key.
            return done(False, False, "auth", str(e))
        except _openai.NotFoundError as e:
            # 404 — a routed model does not exist on this account.
            return done(False, False, "model_not_found", f"{model}: {e}")
        except (_openai.BadRequestError, _openai.UnprocessableEntityError) as e:
            # 400/422 — malformed model id or request. Deterministic.
            return done(False, False, "bad_request", f"{model}: {e}")
        except (
            _openai.RateLimitError,
            _openai.InternalServerError,
            _openai.APITimeoutError,
            _openai.APIConnectionError,
        ) as e:
            from app.services.llm_error_classifier import account_cannot_pay

            if account_cannot_pay(e):
                return done(False, False, "account_unavailable", str(e))
            return done(False, True, "transient_upstream", str(e))
        except Exception as e:  # noqa: BLE001 — unknown failure must not block a boot
            return done(False, True, "unknown", f"{type(e).__name__}: {e}")

    async def call_with_tool(self, req: LLMRequest) -> LLMResponse:
        observation = ProviderObservation()
        try:
            result = await self._call_with_observation(req, observation)
        except BaseException as error:
            # Preserve the original exception/cancellation and known billing.
            error.provider_observation = observation.finish()
            raise
        return replace(result, provider_observation=observation.finish())

    async def _call_with_observation(
        self, req: LLMRequest, observation: ProviderObservation
    ) -> LLMResponse:
        """Generate one strict JSON object through the GPT-5 Responses API.

        Chat Completions cannot combine GPT-5.5 function tools with an explicit
        reasoning effort. Live, its default reasoning consumed the entire 4,096
        token ceiling and emitted no forced tool. Responses supports both the
        requested reasoning effort and strict Structured Outputs, so the adapter
        now returns its JSON object through the unchanged LLMProvider port.
        """
        t0 = observation.start
        from .verdict_wire import compact_request, decode_response, InvalidVerdictWire

        req, compact_verdicts = compact_request(req)
        deadline_s = _effective_deadline_s(req.deadline_s, self._timeout)
        model = _ROUTING_MODELS.get(req.routing_tier or "", self._model)
        # Logical call 2 runs on the configured author model.
        if self._rehab_author_model and req.generation_stage in _AUTHOR_STAGES:
            model = self._rehab_author_model
        tier_downgraded_from: str | None = None
        system_text = _flatten_system_blocks(req.system)
        schema = _to_openai_strict_schema(req.tool_schema)
        # The routing key names the STATIC prefix only. A block flagged
        # `static: False` (the per-case exercise pool) still travels in
        # `instructions`, after the static blocks, so the provider's prefix
        # match is unaffected; it simply no longer scatters identical prefixes
        # across cache machines.
        static_text = _flatten_system_blocks(
            [block for block in req.system if block.get("static", True) is not False]
        )
        # A schema whose wire form carries per-request enums names its stable
        # part for routing (LLMRequest.cache_routing_schema); hashing the wire
        # form gave every verify and recheck request its own key.
        routing_schema = (
            _to_openai_strict_schema(req.cache_routing_schema)
            if isinstance(getattr(req, "cache_routing_schema", None), dict)
            else schema
        )
        cache_key = prompt_cache_key_for(json.dumps(routing_schema, sort_keys=True), static_text)
        output_budget = _responses_total_output_budget(req.max_output_tokens)
        from app.features.plan_generation.application.context_estimator import limits_for

        # The three logical layers size their visible answer from case/claim
        # complexity. A shared 24k wire clamp used to erase that adaptation.
        # Keep legacy callers unchanged; candidate calls may use the approved
        # model's bounded output capacity, measured together with exact input.
        candidate_stage = req.generation_stage in {
            "assess_patient_context",
            "author_grounded_rehabilitation_plan",
            "verify_complete_artifact",
            "repair_rejected_artifact_paths",
            "recheck_repaired_artifact_paths",
            # The presentations size their visible need from their own source
            # (plan_presentations.translation_visible_tokens); the older
            # visible x 2 floor tripled a translation's reservation.
            "translate_plan_presentations",
            "verify_plan_presentations",
        }
        wire_cap = limits_for(model).max_output if candidate_stage else _WIRE_OUTPUT_CAP
        if candidate_stage:
            output_budget = min(
                max(req.max_output_tokens, _MIN_RESPONSES_OUTPUT_TOKENS) * 2, wire_cap
            )
        # MEASURE BEFORE PAYING (G2, INV-1). The exact request is tokenised and
        # the reasoning-inclusive ceiling comes from the stage's measured
        # reasoning share, not "visible x 2". A request that cannot fit the
        # input window with headroom is refused here, typed, unbilled — it was
        # previously discovered at the bill (24,576 / 41,778-token deaths,
        # audit H3 F2) or, worse, never discovered because the case had been
        # silently cut (H3 F3).
        est = _estimate_context(
            stage=getattr(req, "generation_stage", None),
            model=model,
            system_blocks=req.system,
            user_message=req.user_message,
            tool_schema=schema,
            visible_need=req.max_output_tokens,
            wire_cap=wire_cap,
            reasoning_effort=req.thinking_effort or "medium",
        )
        logger.info("llm_context_estimate %s", est.as_log_fields())
        if not est.fits:
            from app.features.plan_generation.application.candidate_recovery import lossless_request

            compact = lossless_request(req)
            if compact.user_message != req.user_message:
                req = compact
                est = _estimate_context(
                    stage=req.generation_stage,
                    model=model,
                    system_blocks=req.system,
                    user_message=req.user_message,
                    tool_schema=schema,
                    visible_need=req.max_output_tokens,
                    wire_cap=wire_cap,
                    reasoning_effort=req.thinking_effort or "medium",
                )
                logger.info("llm_context_lossless_compaction %s", est.as_log_fields())
        if not est.fits:
            raise ContextOverflowError(
                est.refusal_reason or "request does not fit the model window",
                stage=str(getattr(req, "generation_stage", "") or ""),
                input_tokens=est.input_tokens,
                output_ceiling=est.output_ceiling,
                limit_tokens=est.input_limit_with_headroom,
            )
        # Candidate ceilings already include the stage/model reasoning reserve.
        # Applying the older visible*2 rule as another floor defeats that
        # measured allowance. Legacy callers retain their original envelope.
        output_budget = (
            est.output_ceiling if candidate_stage else max(output_budget, est.output_ceiling)
        )
        totals = {"input": 0, "output": 0, "cached": 0}
        # ONE CALL PER REQUEST. The bounded "tier-downgrade retry" that lived
        # here re-issued a timed-out plan-authoring call on the next model
        # down with whatever deadline remained - a third billed authoring in
        # the same attempt, unrecorded when it also timed out (audit A-F5.6).
        # A timeout is a work-size fault: the route tables now size every call
        # to finish inside its deadline, and a call that still does not is
        # reported as LLM_TIMEOUT with its stage and elapsed time, never
        # re-run at the same size and never handed to a slower model.
        # Responses has no declared seed parameter in the pinned SDK. Do not
        # import Chat Completions sampling controls or claim deterministic live
        # answers. Reproduce failures with the encrypted exact-request receipt
        # and replay_provider; new provider runs retain residual sampling variance.
        # Protocol: https://developers.openai.com/api/reference/python/resources/responses/methods/create
        sdk_kwargs = dict(
            model=model,
            instructions=system_text or None,
            input=req.user_message,
            max_output_tokens=output_budget,
            reasoning={"effort": req.thinking_effort or "medium"},
            text={
                "format": {
                    "type": "json_schema",
                    "name": _structured_output_name(req.tool_name),
                    "strict": True,
                    "schema": schema,
                }
            },
            store=False,
            prompt_cache_key=cache_key,
            timeout=deadline_s,
        )
        # Retained four-language staging requests measure transport separately:
        # same models, prompts, schema, reasoning, budgets and retry limits.
        # Bounded repair/recheck belong to the same third logical layer. The
        # shared candidate-stage classification must cover them too; live job
        # 055a6b0f spent another 20.4s in Standard repair with Fast enabled.
        # No model-route change or automatic tier fallback.
        if (
            (
                self._author_fast_enabled
                and req.generation_stage in _AUTHOR_STAGES
            )
            or (self._rehab_fast_enabled and (candidate_stage or req.generation_stage in {
                "translate_plan_presentations", "verify_plan_presentations",
            }))
        ) and model in {"gpt-6-sol", "gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.6-luna"}:
            # FAST ONLY WHEN THE DEADLINE NEEDS IT. Fast is billed at twice the
            # Standard price; for the stages whose answer size is known before
            # the call (verify, repair, recheck) a conservative projection
            # decides whether Standard still fits the time left. Assess and
            # author keep Fast. The decision is recorded on the call.
            from app.features.plan_generation.application.dispatch_budget import (
                slo_seconds_remaining,
            )
            from app.features.plan_generation.application.service_tier_policy import (
                FAST,
                choose_tier,
            )

            # The cheaper tier only when it cannot cost the 240 s SLO: the SLO
            # clock, never the 360 s guardrail's slack (Fable W3-10).
            decision = choose_tier(
                req.generation_stage,
                getattr(req, "answer_items", None),
                slo_seconds_remaining(getattr(req, "generation_deadline_monotonic", None)),
            )
            observation.data["service_tier_decision"] = decision.as_observation()
            if decision.tier == FAST:
                sdk_kwargs["service_tier"] = "fast"
        from app.features.plan_generation.infrastructure.wire_spend_budget import (
            GenerationBudgetExceeded, GenerationSpendCapReached, reserve_wire_budget,
        )
        if model not in _OPENAI_PRICING:
            raise GenerationSpendCapReached('Model pricing is not configured; no budget can be reserved')
        # Reserve at the final wire shape, including hidden reasoning capacity
        # and the requested service tier. Never assume a prompt-cache discount.
        reserved_input = reserved_input_tokens(est.input_tokens)
        try:
            await reserve_wire_budget(
                input_tokens=reserved_input, output_tokens=output_budget,
                cost_usd=str(_estimate_cost(model, reserved_input, output_budget, 0,
                                           service_tier=sdk_kwargs.get('service_tier'))),
                model=model,
            )
        except GenerationBudgetExceeded as refused:
            # COST-AWARE HYBRID ROUTING (D1). The routed tier is a capability
            # choice; the job's spend cap is the owner's limit. A frontier route
            # whose worst-case reservation cannot fit what the job has left was
            # refused here before any request, and the job ended a spend-cap
            # draft (four-language author on gpt-5.6-sol: $6.51 > $5). It now
            # takes the most capable route that fits - nothing was sent, so this
            # is a choice of model, not a retry. A pinned model is the operator's
            # explicit choice and is never replaced; any other refusal stands.
            lower = _ROUTING_MODELS.get("balanced")
            pinned = bool(self._rehab_author_model and req.generation_stage in _AUTHOR_STAGES)
            if (pinned or model != _ROUTING_MODELS.get("frontier") or not lower
                    or set(refused.dimensions) != {"cost_usd"}):
                raise
            tier_downgraded_from, model = model, lower
            wire_cap = limits_for(model).max_output if candidate_stage else _WIRE_OUTPUT_CAP
            est = _estimate_context(
                stage=getattr(req, "generation_stage", None), model=model, system_blocks=req.system,
                user_message=req.user_message, tool_schema=schema, visible_need=req.max_output_tokens,
                wire_cap=wire_cap, reasoning_effort=req.thinking_effort or "medium",
            )
            if not est.fits:
                raise
            output_budget = est.output_ceiling if candidate_stage else max(output_budget, est.output_ceiling)
            sdk_kwargs.update(model=model, max_output_tokens=output_budget)
            observation.data["cost_route_step_down"] = {
                "from": tier_downgraded_from, "to": model, "reason": "GENERATION_COST_CAP",
            }
            logger.warning("llm_cost_route_step_down stage=%s from=%s to=%s",
                           req.generation_stage, tier_downgraded_from, model)
            reserved_input = reserved_input_tokens(est.input_tokens)
            await reserve_wire_budget(
                input_tokens=reserved_input, output_tokens=output_budget,
                cost_usd=str(_estimate_cost(model, reserved_input, output_budget, 0,
                                           service_tier=sdk_kwargs.get('service_tier'))),
                model=model,
            )
        observation.enter(sdk_kwargs)
        # A stream that delivered its terminal event is closed AFTER the answer's
        # deadline scope, never inside it (A08-1). See `_stream_response`.
        settled_streams: list[Any] = []
        try:
            try:
                # STREAMED, SO A DEGENERATE ANSWER IS SEEN WHILE IT HAPPENS. One
                # non-streamed create() showed nothing until the ceiling or the
                # deadline ended it: job f02805cf spent 156 s and 36,590 tokens
                # on a whitespace loop that began at char 1,693. The terminal
                # event carries the same `Response` the non-streamed call
                # returned, so everything below this block is unchanged.
                response = await asyncio.wait_for(
                    self._stream_response(
                        sdk_kwargs,
                        observation,
                        model=model,
                        stage=str(getattr(req, "generation_stage", None) or ""),
                        started=t0,
                        settled_streams=settled_streams,
                    ),
                    timeout=deadline_s,
                )
            except BaseException as error:
                observation.raised(error)
                raise
            finally:
                for settled in settled_streams:
                    await _close_settled_stream(settled)
            observation.returned(response)
        except (asyncio.TimeoutError, TimeoutError, _openai.APITimeoutError) as e:
            elapsed = time.monotonic() - t0
            logger.warning(
                "%s responses deadline exceeded model=%s stage=%s deadline_s=%.0f elapsed_s=%.1f",
                type(self).__name__,
                model,
                getattr(req, "generation_stage", None),
                deadline_s,
                elapsed,
            )
            timeout_error = TimeoutError(
                f"{type(self).__name__} generation exceeded per-call deadline of {deadline_s:.0f}s"
            )
            timeout_error.deadline_ceiling_reached = deadline_s >= self._timeout
            timeout_error.effective_deadline_s = deadline_s
            raise timeout_error from e

        usage = getattr(response, "usage", None)
        totals["input"] = int(getattr(usage, "input_tokens", 0) or 0)
        totals["output"] = int(getattr(usage, "output_tokens", 0) or 0)
        totals["cached"] = cached_prompt_tokens(usage)
        written = cache_write_tokens(usage)
        served_tier = observation.data.get("returned_service_tier")
        # Keep both raw observations and price the actual served tier. Fast
        # requests normally report priority: OpenAI documents those as aliases,
        # not degraded service. Genuine substitutions still produce a warning.
        from app.features.plan_generation.application.service_tiers import service_tiers_match
        requested_tier = sdk_kwargs.get("service_tier")
        if requested_tier and served_tier and not service_tiers_match("openai", requested_tier, served_tier):
            logger.warning(
                "llm_service_tier_mismatch requested=%s returned=%s model=%s stage=%s",
                requested_tier,
                served_tier,
                model,
                getattr(req, "generation_stage", None),
            )
        # THE BILLED USAGE TRAVELS WITH THE FAILURE. A truncated or incomplete
        # response still carries a full `usage` object; discarding it here is
        # why the six production truncations of 2026-09-02 (16-42k tokens each
        # on the frontier tier) were recorded nowhere (audit C-C6). The call
        # ledger reads `exc.usage` and books the spend under the stage.
        _billed = {
            "input_tokens": totals["input"],
            "output_tokens": totals["output"],
            "cached_tokens": totals["cached"],
            "cache_creation_tokens": written,
            "reasoning_tokens": response_reasoning_tokens(response),
            "estimated_cost_usd": self._cost_for(
                model,
                totals["input"],
                totals["output"],
                totals["cached"],
                cache_write_tokens=written,
                service_tier=served_tier,
            ),
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "model": str(getattr(response, "model", model) or model),
            "provider": "openai",
        }
        if _responses_incomplete_reason(response) == "max_output_tokens":
            err = ToolCallMissingError(
                "OpenAI Responses API exhausted its reasoning-inclusive "
                f"{output_budget}-token ceiling for {req.tool_name!r}; completed work "
                "was not discarded by an identical restart",
                code="LLM_TRUNCATED",
            )
            err.usage = _billed
            # What the retry must change (OM-4): the ceiling this call used and
            # the model's stated limit. candidate_recovery re-buys a truncation
            # only with a higher ceiling, never the identical request.
            err.output_ceiling = int(output_budget)
            err.model_output_limit = int(wire_cap)
            # The partial text the provider did return travels with the
            # failure into the encrypted call ledger (call_recorder stores
            # `response_artifact` as response_json on a failed row). Without
            # it a truncation left no way to see WHAT ran away - the 18,350-
            # token assess truncation on staging could only be sized from its
            # retry. Diagnostic only: never parsed, never a checkpoint.
            err.response_artifact = {
                "truncated": True,
                "partial_output_text": str(getattr(response, "output_text", "") or ""),
            }
            raise err

        raw_text = str(getattr(response, "output_text", "") or "")
        if getattr(response, "status", None) != "completed" or not raw_text:
            err = ToolCallMissingError(
                "OpenAI Responses API did not return completed structured output "
                f"for {req.tool_name!r}; status={getattr(response, 'status', None)!r} "
                f"reason={_responses_incomplete_reason(response)!r}"
            )
            err.usage = _billed
            raise err
        try:
            tool_input = json.loads(raw_text)
        except json.JSONDecodeError as e:
            err = ToolCallMissingError(
                f"OpenAI strict structured output was not valid JSON for {req.tool_name!r}"
            )
            err.usage = _billed
            raise err from e
        if not isinstance(tool_input, dict):
            err = ToolCallMissingError(
                f"OpenAI strict structured output was not an object for {req.tool_name!r}"
            )
            err.usage = _billed
            raise err

        # Strict wire schemas encode original optional omissions as null. Put
        # only those omissions back before the candidate validates its original
        # contract. Keep raw_text unchanged for encrypted forensic provenance.
        try:
            tool_input = _restore_strict_optional_omissions(tool_input, req.tool_schema)
            if compact_verdicts:
                tool_input = decode_response(tool_input)
        except InvalidVerdictWire as exc:
            err = ToolCallMissingError("The verifier response used invalid wire metadata keys")
            err.usage = _billed
            err.response_artifact = tool_input
            raise err from exc
        except Exception as exc:
            # A local adapter fault is not malformed vendor JSON, and must not
            # erase the known bill or trigger another paid semantic request.
            err = LLMPostprocessingError(
                "The completed model response needs local technical recovery."
            )
            err.usage = _billed
            # Diagnostic object only: never an accepted checkpoint or plan.
            # The call recorder encrypts artifacts and retains the error outcome.
            err.response_artifact = tool_input
            raise err from exc

        latency_ms = int((time.monotonic() - t0) * 1000)
        cost = _billed["estimated_cost_usd"]
        if totals["input"] > reserved_input:
            # The reservation is the engine's own count; it has never been below
            # the billed input. If it ever is, the spend cap was reserved short.
            logger.warning("input_reservation_exceeded stage=%s reserved=%d billed=%d",
                           getattr(req, "generation_stage", None), reserved_input, totals["input"])
        _reasoning = response_reasoning_tokens(response)
        logger.info(
            "openai_responses_call model=%s in=%d cached=%d out=%d reasoning=%d "
            "latency_ms=%d cost_usd=%.4f status=%s",
            model,
            totals["input"],
            totals["cached"],
            totals["output"],
            _reasoning,
            latency_ms,
            cost,
            getattr(response, "status", None),
        )
        return LLMResponse(
            # Carried, not merely logged: this is the quantity that exhausts
            # the reasoning-inclusive ceiling, and it used to end at the log
            # line above.
            reasoning_tokens=_reasoning,
            tool_input=tool_input,
            raw_text=raw_text,
            input_tokens=totals["input"],
            output_tokens=totals["output"],
            cache_read_tokens=totals["cached"],
            cache_creation_tokens=written,
            latency_ms=latency_ms,
            model=str(getattr(response, "model", model) or model),
            estimated_cost_usd=cost,
            truncated=False,
            stop_reason=str(getattr(response, "status", "completed") or "completed"),
            provider="openai",
            tier_downgraded_from=tier_downgraded_from,
        )

    async def _stream_response(
        self,
        sdk_kwargs: dict[str, Any],
        observation: ProviderObservation,
        *,
        model: str,
        stage: str,
        started: float,
        settled_streams: list[Any] | None = None,
    ) -> Any:
        """Consume one streamed Responses call and return its final `Response`.

        CLOSE OWNERSHIP (A08-1). Once the terminal event has arrived the answer
        is complete and billed; closing the connection is transport cleanup. A
        close that hangs here ran inside the caller's `wait_for(deadline_s)`,
        turned a completed answer into a per-call timeout and made the recovery
        layer buy it again. When `settled_streams` is given, a stream that
        delivered its terminal event is handed to the caller, which closes it
        outside the deadline with its own bounded wait. Every other ending
        (degenerate abort, error event, cancellation, transport fault) still
        closes here, before the exception leaves: an aborted stream keeps
        generating, and billing, until its connection is closed.

        Uses `responses.create(..., stream=True)` (openai 2.21: an `AsyncStream`
        of `ResponseStreamEvent`). Visible text arrives as
        `response.output_text.delta`; the call ends with exactly one of
        `response.completed`, `response.incomplete` or `response.failed`, each
        carrying the full `Response` object a non-streamed call returns (status,
        incomplete_details, output, usage, service_tier). That object is what
        this returns, so strict-schema parsing, the truncation check, billing,
        the call ledger and the service-tier observation read exactly what they
        read before.

        The only judgement made here is the degeneration watchdog: a run of
        consecutive JSON whitespace reaching `_DEGENERATE_WHITESPACE_RUN`
        aborts the stream and raises `DegenerateOutputError`. No content is
        inspected; a character is either whitespace or it is not.
        """
        real_api_gate.check("openai", str(sdk_kwargs.get("model") or ""))
        stream = await self._client.responses.create(**sdk_kwargs, stream=True)
        observation.stream_opened(_stream_request_id(stream))
        final: Any = None
        parts: list[str] = []
        run = 0
        longest = 0
        try:
            async for event in stream:
                kind = getattr(event, "type", None)
                if kind == "response.output_text.delta":
                    delta = str(getattr(event, "delta", "") or "")
                    parts.append(delta)
                    for character in delta:
                        if character in _JSON_WHITESPACE:
                            run += 1
                            if run > longest:
                                longest = run
                        else:
                            run = 0
                    observation.stream_delta(len(delta), longest)
                    # The longest run, not the current one: a run can reach the
                    # bound inside a delta that then ends in a non-space.
                    if longest >= _DEGENERATE_WHITESPACE_RUN:
                        observation.stream_ended("degenerate_abort")
                        raise self._degenerate(
                            "".join(parts),
                            model=model,
                            stage=stage,
                            started=started,
                            whitespace_run=longest,
                        )
                elif kind in _TERMINAL_STREAM_EVENTS:
                    final = getattr(event, "response", None)
                    observation.stream_ended(_TERMINAL_STREAM_EVENTS[kind])
                    # The terminal event is the provider's result, including
                    # its usage. Waiting for transport EOF after it can turn
                    # an already completed, billed response into a timeout
                    # and cause the recovery layer to purchase it again.
                    break
                elif kind == "error":
                    # The provider ended the stream with an error event instead
                    # of a terminal response. Raised as the SDK's own APIError,
                    # the type the SDK raises for an error payload mid-stream.
                    observation.stream_ended("error")
                    raise _openai.APIError(
                        str(getattr(event, "message", "") or "provider stream error"),
                        _stream_http_request(stream),
                        body={
                            "code": getattr(event, "code", None),
                            "param": getattr(event, "param", None),
                        },
                    )
        finally:
            if final is not None and settled_streams is not None:
                settled_streams.append(stream)
            else:
                await _close_stream(stream)
        if final is None:
            # The connection ended without any terminal event: a transport
            # failure, not an answer. Classified as a connection error.
            raise _openai.APIConnectionError(
                message="The provider stream ended without a terminal response event.",
                request=_stream_http_request(stream),
            )
        request_id = _stream_request_id(stream)
        if request_id and _optional_request_id(final) is None:
            # A non-streamed call's Response carries `_request_id` from the
            # HTTP headers; the streamed one is built from the event body, so
            # the same header is attached here.
            try:
                final._request_id = request_id
            except Exception:  # noqa: BLE001 - telemetry never breaks a response
                pass
        return final

    def _degenerate(
        self,
        partial_text: str,
        *,
        model: str,
        stage: str,
        started: float,
        whitespace_run: int,
    ) -> DegenerateOutputError:
        elapsed_s = time.monotonic() - started
        logger.warning(
            "llm_degenerate_output_aborted model=%s stage=%s whitespace_run=%d "
            "output_chars=%d elapsed_s=%.1f",
            model,
            stage,
            whitespace_run,
            len(partial_text),
            elapsed_s,
        )
        err = DegenerateOutputError(
            f"The provider's structured answer degenerated into a run of {whitespace_run} "
            f"consecutive whitespace characters after {len(partial_text)} characters; "
            "the stream was aborted before it could consume the generation budget.",
            stage=stage,
            elapsed_s=round(elapsed_s, 1),
            whitespace_run=whitespace_run,
            output_chars=len(partial_text),
        )
        # An aborted stream never receives the provider's usage event, so no
        # token count is known and none is invented: the ledger keeps tokens
        # NULL exactly as for a timeout. The observation carries the delta
        # count and visible characters instead.
        err.usage = {
            "latency_ms": int(elapsed_s * 1000),
            "model": model,
            "provider": "openai",
        }
        # Diagnostic only, as for a truncation: stored encrypted on the failed
        # call row, never parsed, never a checkpoint.
        err.response_artifact = {
            "degenerate": True,
            "whitespace_run": whitespace_run,
            "partial_output_text": partial_text,
        }
        return err

    def _cost_for(
        self,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cached_tokens: int,
        *,
        cache_write_tokens: int = 0,
        service_tier: str | None = None,
    ) -> float:
        """Vendor rates for THIS provider. Subclasses override with their own."""
        return _estimate_cost(
            model,
            input_tokens,
            output_tokens,
            cached_tokens,
            cache_write_tokens=cache_write_tokens,
            service_tier=service_tier,
        )


# THE DEGENERATION BOUND: consecutive JSON whitespace characters (RFC 8259
# insignificant whitespace: space, tab, LF, CR) at which an answer is declared
# degenerate and its stream aborted.
#
# What a legitimate answer can contain. Between tokens, JSON whitespace is
# indentation: a newline plus one indent per nesting level. The deepest schema
# the pipeline sends (GROUNDED_REHAB_PLAN_SCHEMA) nests instances 7 levels deep,
# so even a tab- or 8-space-per-level layout has runs of at most 1 + 7 * 8 = 57
# characters. Inside a string only spaces can repeat raw, because RFC 8259
# requires tab, LF and CR to be escaped there.
#
# What the defect contains. Job f02805cf's stored partial output was 156,264
# characters, whitespace from char 1,693 to the end: a run of roughly 154,500.
#
# 1,024 is ~18x the largest legitimate run and under 1% of the observed one. At
# the ~4.2 characters per token of that loop (154,500 chars / 36,590 tokens)
# it is ~245 tokens, which the measured 93-187 tokens/s emits in 1.3-2.6 s.
# A degenerate answer is therefore aborted seconds after it starts instead of
# consuming the whole 180 s generation budget.
_DEGENERATE_WHITESPACE_RUN = 1024
_JSON_WHITESPACE = frozenset(" \t\n\r")
_TERMINAL_STREAM_EVENTS = {
    "response.completed": "completed",
    "response.incomplete": "incomplete",
    "response.failed": "failed",
}


def _stream_http_request(stream: Any) -> Any:
    """The HTTP request behind a stream, for the SDK error types that need one."""
    import httpx

    request = getattr(getattr(stream, "response", None), "request", None)
    if isinstance(request, httpx.Request):
        return request
    return httpx.Request("POST", "https://api.openai.com/v1/responses")


def _stream_request_id(stream: Any) -> str | None:
    """`x-request-id` of the streamed HTTP response, the id `_request_id` holds."""
    try:
        headers = getattr(getattr(stream, "response", None), "headers", None)
        value = headers.get("x-request-id") if headers is not None else None
    except Exception:  # noqa: BLE001 - optional telemetry
        return None
    return value if isinstance(value, str) and value else None


def _optional_request_id(response: Any) -> Any:
    try:
        return getattr(response, "_request_id", None)
    except Exception:  # noqa: BLE001 - optional telemetry
        return None


# The close of a stream whose answer is already complete waits at most this
# long. Long enough for a healthy connection to release (milliseconds), short
# enough that a hung close cannot hold a completed generation stage.
_STREAM_CLOSE_TIMEOUT_S = 2.0


async def _close_settled_stream(stream: Any) -> None:
    """Close a stream after its terminal event, bounded and outcome-neutral."""
    try:
        await asyncio.wait_for(_close_stream(stream), timeout=_STREAM_CLOSE_TIMEOUT_S)
    except (asyncio.TimeoutError, TimeoutError):
        logger.warning(
            "openai_stream_close_timed_out_after_terminal_event timeout_s=%.1f",
            _STREAM_CLOSE_TIMEOUT_S,
        )


async def _close_stream(stream: Any) -> None:
    """Release the HTTP connection. An aborted stream keeps generating, and
    billing, at the provider until its connection is closed."""
    for name in ("close", "aclose"):
        closer = getattr(stream, name, None)
        if callable(closer):
            try:
                result = closer()
                if asyncio.iscoroutine(result) or isinstance(result, asyncio.Future):
                    await result
            except Exception:  # noqa: BLE001 - closing never replaces the outcome
                logger.debug("openai_stream_close_failed", exc_info=True)
            return


def _structured_output_name(tool_name: str) -> str:
    """Responses schema names allow alphanumerics, underscores and hyphens."""
    cleaned = "".join(c if c.isalnum() or c in "_-" else "_" for c in tool_name)
    return (cleaned or "structured_output")[:64]


# Logical call 2's one request.
_AUTHOR_STAGES = frozenset({"author_grounded_rehabilitation_plan"})


def _to_openai_strict_schema(value: Any) -> Any:
    """Translate Pydantic JSON Schema to OpenAI strict Structured Outputs.

    Strict schemas require every object property in ``required`` and reject
    defaults. A property optional in the original contract must therefore gain
    an explicit null alternative: otherwise an unknown duration or dose is
    forced into an invented non-null value. The domain maps optional nulls to
    absence. Required properties and all supplied-value constraints stay intact.
    """
    if isinstance(value, list):
        return [_to_openai_strict_schema(item) for item in value]
    if not isinstance(value, dict):
        return value
    out = {key: _to_openai_strict_schema(item) for key, item in value.items() if key != "default"}
    if out.get("type") == "object" or "properties" in out:
        properties = out.get("properties") or {}
        original_required = set(value.get("required") or [])
        out["properties"] = {
            name: schema if name in original_required else {"anyOf": [schema, {"type": "null"}]}
            for name, schema in properties.items()
        }
        out["required"] = list(properties)
        out["additionalProperties"] = False
    return out


def _restore_strict_optional_omissions(value: Any, schema: dict[str, Any]) -> Any:
    """Undo wire-only null alternatives without changing supplied clinical values.

    Nullable source fields retain null. Required nulls and unknown keys retain
    their validation errors. This only restores omission at originally optional,
    nonnullable properties, recursively through the tool's objects and arrays.
    """
    validator = Draft202012Validator(schema)

    def resolved(node: Any) -> Any:
        seen: set[str] = set()
        while isinstance(node, dict) and isinstance(node.get("$ref"), str):
            ref = node["$ref"]
            if not ref.startswith("#/") or ref in seen:
                break
            seen.add(ref)
            target: Any = schema
            for segment in ref[2:].split("/"):
                target = target[segment.replace("~1", "/").replace("~0", "~")]
            node = {**target, **{key: item for key, item in node.items() if key != "$ref"}}
        return node

    def visit(item: Any, node: Any) -> Any:
        node = resolved(node)
        if not isinstance(node, dict):
            return item
        for union in ("anyOf", "oneOf"):
            if union in node:
                # Select only an alternative whose original constraints accept
                # the restored value; never erase an invalid required value to
                # make a different clinical alternative appear valid.
                for branch in node[union]:
                    restored = visit(item, branch)
                    if validator.evolve(schema=node).is_valid(restored):
                        return restored
                return item
        if isinstance(item, dict) and "properties" in node:
            properties = node["properties"]
            required = set(node.get("required") or [])
            restored = {}
            for key, current in item.items():
                if key not in properties:
                    restored[key] = current
                    continue
                child = properties[key]
                if (
                    current is None
                    and key not in required
                    and not validator.evolve(schema=child).is_valid(None)
                ):
                    continue
                restored[key] = visit(current, child)
            return restored
        if isinstance(item, list) and isinstance(node.get("items"), dict):
            return [visit(child, node["items"]) for child in item]
        return item

    return visit(value, schema)


def _responses_incomplete_reason(response: Any) -> str | None:
    details = getattr(response, "incomplete_details", None)
    reason = getattr(details, "reason", None)
    return str(reason) if reason else None


def response_reasoning_tokens(response: Any) -> int:
    usage = getattr(response, "usage", None)
    details = getattr(usage, "output_tokens_details", None)
    value = getattr(details, "reasoning_tokens", 0)
    return int(value) if isinstance(value, int) and value >= 0 else 0


def prompt_cache_key_for(tools_json: str, system_text: str) -> str:
    """A routing hint for requests that share a cached prefix.

    OpenAI's prompt cache is per-machine. `test_prompt_prefix_is_cacheable`
    proves this prompt's prefix repeats byte-for-byte between generations, and
    production still measured `cache_read_tokens` 0 on 32 consecutive jobs —
    identical prefixes were scattering across machines and each one missed.

    Deriving the key from the prefix is correct by construction: same prefix,
    same key. It also lands on the right cardinality — one key per
    segment x language x specialty, which is what actually varies, rather than
    one per request (which would fragment routing all over again).

    A digest, never the text: this value is sent to a third party and appears in
    logs, and the system block carries clinical content.
    """
    digest = hashlib.sha256()
    # Length-prefixed so the boundary cannot be slid: ("ab", "c") and ("a", "bc")
    # are different prefixes and must not collide.
    digest.update(str(len(tools_json)).encode())
    digest.update(b"\x00")
    digest.update(tools_json.encode("utf-8", "replace"))
    digest.update(b"\x00")
    digest.update(system_text.encode("utf-8", "replace"))
    return digest.hexdigest()[:32]


def _flatten_system_blocks(blocks: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        text = block.get("text")
        if isinstance(text, str) and text:
            parts.append(text)
    return "\n\n".join(parts)


class ToolArgumentsTruncated(RuntimeError):
    """The model emitted a tool call whose JSON arguments stop mid-value.

    Distinct from a generic RuntimeError ON PURPOSE. `use_case` already retries
    with a raised output budget when `response.truncated` is set, but that check
    sits AFTER tool extraction — so a truncated emission used to raise here and
    surface as LLM_UPSTREAM_ERROR, and the recovery never ran.

    Observed live 2026-07-26: every DeepSeek plan generation failed with
    "Unterminated string starting at line 1 column 18419" on a ~15-18k-token
    plan. Not a transient upstream outage — an output ceiling, which is exactly
    what the budget-raise recovery is for.

    Must NOT subclass TimeoutError: the auto->forced-tool cutover keys on that
    type, and a truncation is not a timeout.
    """


def _extract_tool_input(message: Any, tool_name: str) -> dict[str, Any]:
    tool_calls = getattr(message, "tool_calls", None) or []
    for call in tool_calls:
        fn = getattr(call, "function", None)
        if fn is None or getattr(fn, "name", "") != tool_name:
            continue
        raw_args = getattr(fn, "arguments", "") or ""
        try:
            parsed = json.loads(raw_args)
        except json.JSONDecodeError as e:
            # Non-empty arguments that fail to decode were cut off mid-emission.
            # Report it as TRUNCATION so the caller can raise the budget and
            # retry, rather than as a terminal error. An EMPTY payload is a
            # different fault (nothing was emitted) and stays a plain error —
            # more budget cannot fix it, and retrying would loop.
            if raw_args.strip():
                raise ToolArgumentsTruncated(
                    f"tool_call arguments truncated after {len(raw_args)} chars: {e}"
                ) from e
            raise RuntimeError(f"OpenAI tool_call arguments not valid JSON: {e}") from e
        if not isinstance(parsed, dict):
            raise RuntimeError("OpenAI tool_call arguments must decode to a dict")
        if (
            len(parsed) == 1
            and next(iter(parsed)) in _WRAPPER_KEYS
            and isinstance(next(iter(parsed.values())), dict)
        ):
            return next(iter(parsed.values()))
        return parsed
    raise ToolCallMissingError(
        f"OpenAI response did not contain expected tool_call for {tool_name!r}"
    )


def cached_prompt_tokens(usage: object | None) -> int:
    """How much of this prompt OpenAI served from its cache.

    Chat Completions reports ``usage.prompt_tokens_details.cached_tokens``;
    Responses reports ``usage.input_tokens_details.cached_tokens``. Both count
    charges those tokens at a reduced rate. This provider used to hardcode 0
    with a comment that cache fields "don't apply to OpenAI", so across 32 real
    jobs the figure read 0 every time against ~51,000 input tokens each — the
    one number that would say whether the five segmented calls share a cached
    prefix, reported as a constant.

    Anything that is not a plausible count reads as 0. A cost figure is worth
    less than a job, so a malformed usage block must never raise here, and a
    value larger than the prompt it came from is nonsense rather than a saving.
    """
    if usage is None:
        return 0
    details = getattr(usage, "input_tokens_details", None) or getattr(
        usage, "prompt_tokens_details", None
    )
    if details is None:
        return 0
    cached = getattr(details, "cached_tokens", None)
    if not isinstance(cached, int) or isinstance(cached, bool) or cached < 0:
        return 0
    prompt = getattr(usage, "input_tokens", None)
    if prompt is None:
        prompt = getattr(usage, "prompt_tokens", None)
    if isinstance(prompt, int) and not isinstance(prompt, bool) and cached > prompt:
        return prompt
    return cached


def cache_write_tokens(usage: Any) -> int:
    """Only reported writes, bounded by the uncached portion of total input."""
    details = getattr(usage, "input_tokens_details", None)
    written = getattr(details, "cache_write_tokens", None)
    total = getattr(usage, "input_tokens", None)
    if type(written) is not int or written < 0 or type(total) is not int:
        return 0
    return min(written, max(0, total - cached_prompt_tokens(usage)))


def _estimate_cost(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cached_tokens: int,
    *,
    cache_write_tokens: int = 0,
    service_tier: str | None = None,
) -> float:
    """`cached_tokens` has no default on purpose: a caller that forgets it is
    the exact defect this signature replaced, and the type checker now says so
    instead of the ledger quietly over-billing 48.7% of its input."""
    rates = rates_or_default("openai", model, _OPENAI_PRICING.get(model), _DEFAULT_OPENAI_PRICING)
    # Price the RETURNED tier; a requested Fast call may be served at Standard.
    # Published 2026-09-24: https://openai.com/api-fast-mode/
    if service_tier in {"fast", "priority"} and model in {
        "gpt-6-sol",
        "gpt-5.6-sol",
        "gpt-5.6",
        "gpt-5.6-terra",
        "gpt-5.6-luna",
    }:
        rates = TokenRates(
            rates.input * 2,
            rates.output * 2,
            rates.cached_input * 2 if rates.cached_input is not None else None,
            rates.cache_write * 2 if rates.cache_write is not None else None,
        )
    # The published threshold uses the provider's full input count, including
    # cache reads. Once crossed, the surcharge covers the whole request, not
    # only tokens above the threshold. Never use the local context estimate.
    if model in _LONG_CONTEXT_PRICING_MODELS and input_tokens > 272_000:
        rates = TokenRates(
            input=rates.input * 2,
            output=rates.output * 1.5,
            cached_input=rates.cached_input * 2 if rates.cached_input is not None else None,
            cache_write=rates.cache_write * 2 if rates.cache_write is not None else None,
        )
    return _shared_estimate_cost(
        rates,
        convention=INPUT_INCLUDES_CACHED_AND_WRITES,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_input_tokens=cached_tokens,
        cache_write_tokens=cache_write_tokens,
        vendor="openai",
        model=model,
    )
