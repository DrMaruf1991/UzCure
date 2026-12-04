"""Plan generation v2 settings.

Required keys are declared with `Field(...)` (no default) — startup fails
with `ValidationError` if missing, per project policy. Tunable knobs have
sane defaults so deployment doesn't require them in `.env`.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from pydantic import Field, PrivateAttr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Seconds reserved inside the job watchdog for the pipeline work AROUND the LLM
# call — exercise-pool selection, evidence retrieval (PubMed/NCBI), the safety
# gate, exercise resolution, ledger write. Live production data (median 423s
# end-to-end vs a ~245s LLM call) puts this overhead near 150s; 60 is a
# conservative floor so a single bounded LLM call plus this overhead cannot, by
# construction, be configured to exceed the outcome watchdog.
_OUTCOME_DOWNSTREAM_RESERVE_S = 60


# ── Model-derived timeout budget (ROOT FIX for "Sonnet-era timeouts on an Opus
#    deployment") ──────────────────────────────────────────────────────────────
# The three deadlines below were a single set of constants sized for one model
# (claude-sonnet-4-6). When production switched to Opus — 2.8x faster — they were
# left untouched, so a stalled generation ran to the 600s watchdog (~10 min) that
# a fast model never needs. Hard-coding a new set of Opus numbers would just move
# the same latent bug to the next model switch. Instead the DEFAULT budget is
# DERIVED from the configured model's measured latency profile, so it can never
# again be silently mismatched to the running model. An explicit env override
# (PLAN_V2_*_TIMEOUT_SECONDS) still wins — ops retain full control.
#
# Each profile is (outcome, provider) seconds. Values come from REAL
# measurements, not projections, and every provider deadline is proven to sit
# ABOVE the model's throughput ceiling so a valid call can NEVER be aborted:
#   • Opus (72 tok/s measured): provider=300s ⇒ 300 × 72 ≈ 21,600 output tokens —
#     ~3x the largest plan ever observed (~12k heavy / 6.5k median). A valid Opus
#     generation physically cannot reach 300s of streaming; the ceiling only ever
#     fires on a genuine stall. e2e median 98s / p95 183s → outcome 480s leaves a
#     legit retry+forced-recovery heavy case (~410s) full headroom while cutting
#     the stall tail from 600s → 480s.
#   • Sonnet (measured ~245–330s LLM, e2e median 423s / p90 509s): the original,
#     hard-won budget is preserved verbatim — a slow model genuinely needs it.
# Fallback for an unrecognized model = the Sonnet (largest/safest) budget, so a
# new model can only ever get a MORE generous budget by default, never a tighter
# one. A CI guard (test_timeout_budget_model_derived) fails if the running model
# has no profile AND the fallback would change behaviour unexpectedly.
# Opus 4.x is SLOWER per token and does more extended-thinking than Sonnet, so a
# comprehensive generation on a large/complex case runs LONGER than Sonnet's — yet
# Opus previously carried a TIGHTER budget (480/300/300) than Sonnet (600/480/480).
# That inversion made large real-world cases un-generatable: a complex case whose
# single thinking call needs >300s hit the grace, cut over to a forced recovery
# that _forced_recovery_deadline_s then starved (≈ outcome − grace − reserve left),
# so the whole job ran to the 480s watchdog → JOB_TIMEOUT and the doctor got
# nothing after ~8 min. LIVE-CONFIRMED: every JOB_TIMEOUT in prod history was a
# >22k-char case (27k, 39k) with ZERO completed llm_usage_logs row — the call never
# finished inside the tight budget. Opus now gets the widest budget so ONE
# comprehensive call fits without any recovery: 660s per call (vs 300), 720s total.
# Complex case histories are the norm in medicine, so this must hold for the whole
# class, not just typical cases. (The frontend poll ceiling in clinicalApi.js is
# raised in lockstep to 780s so it surfaces the result instead of its own timeout.)
# The OUTCOME ceiling — not the grace — is what was wrong. Two requirements had
# been in direct conflict:
#   (a) a complex case's ONE comprehensive thinking call must fit inside the grace,
#       so it never has to fall back at all (test_opus_single_call_budget_fits_a_
#       complex_generation: grace >= 540; Sonnet prod p90 was ~509s end-to-end);
#   (b) when a call DOES stall, the forced-tool recovery must have budget to run in.
# At 720/660/660 (a) held and (b) did not: the recovery got 720 - 660 - 15 = 45s,
# which _forced_recovery_deadline_s's own docstring already warned about ("defaults
# to == the provider timeout, leaving the forced recovery almost no room").
# LIVE-CONFIRMED 2026-07-26: a uz-cyrl thinking call ran past 660s and the job died
# with nothing, because the fallback it was supposed to have had none.
# Shrinking the grace would have satisfied (b) by breaking (a) — re-introducing the
# 480/300/300 regression. Widening the outcome satisfies BOTH: the thinking call
# keeps its full 660s, and a stall still leaves 1020 - 660 - 15 = 345s for the
# forced call (thinking OFF, fast). Healthy generations are untouched — en/ru/uz
# complete in 206-235s. The frontend poll ceiling in clinicalApi.js moves in
# lockstep to 1080000ms. (The history above quotes triples: the third number was
# the incumbent's auto-tool grace, deleted with it in P1-T13.)
_TIMEOUT_PROFILE_OPUS = (1020, 660)
# Sonnet had the same starved-recovery defect (600/480/480 → 105s to recover in);
# widened on the same principle.
_TIMEOUT_PROFILE_SONNET = (840, 480)
_MODEL_TIMEOUT_PROFILE: dict[str, tuple[int, int]] = {
    "claude-opus-4-8": _TIMEOUT_PROFILE_OPUS,
    "claude-opus-4-7": _TIMEOUT_PROFILE_OPUS,
    "claude-opus-4-6": _TIMEOUT_PROFILE_OPUS,
    "claude-opus-4-5": _TIMEOUT_PROFILE_OPUS,
    "claude-sonnet-4-6": _TIMEOUT_PROFILE_SONNET,
    "claude-sonnet-4-5": _TIMEOUT_PROFILE_SONNET,
}
# EVERY MODEL THE ENGINE ROUTES GETS THE GENERATION CONTRACT (V2-C85, C8-5,
# OM-20). The table above names Anthropic models, whose adapters the provider
# wave deleted; the engine routes OpenAI models only, and every one of them
# (gpt-6-sol on staging) fell through to "the largest known budget", the Opus
# 1020/660 s profile, which then exceeded the field's own le=780 bound through
# the after-validator. A plan attempt is bounded by one clock (decision D-1:
# PLAN_V2_GENERATION_DEADLINE_SECONDS, default 360 s guardrail; 240 s is the SLO) and every call is cut to
# what remains of it (dispatch_budget), so the profile of a routed model is that
# clock: the watchdog outcome is the deadline plus its finalization tail, and
# the provider figure keeps the downstream reserve the budget validator requires.
def _contract_profile() -> tuple[int, int]:
    from app.features.plan_generation.application.dispatch_budget import (
        GENERATION_FINALIZATION_TAIL_SECONDS,
        generation_deadline_seconds,
    )

    outcome = int(generation_deadline_seconds() + GENERATION_FINALIZATION_TAIL_SECONDS)
    return outcome, outcome - _OUTCOME_DOWNSTREAM_RESERVE_S


def timeout_profile_for(model: str) -> tuple[int, int]:
    """Return (outcome, provider) seconds for the configured model.

    Prefix-matched so a dated variant (e.g. ``claude-opus-4-8-20260115``) still
    resolves to its family profile. Every other model, i.e. every model the
    engine routes, gets the attempt-deadline contract (_contract_profile).
    """
    m = (model or "").lower()
    if m in _MODEL_TIMEOUT_PROFILE:
        return _MODEL_TIMEOUT_PROFILE[m]
    for known, profile in _MODEL_TIMEOUT_PROFILE.items():
        if m.startswith(known):
            return profile
    if m.startswith("claude-opus"):
        return _TIMEOUT_PROFILE_OPUS
    if m.startswith("claude-sonnet"):
        return _TIMEOUT_PROFILE_SONNET
    return _contract_profile()


class PlanV2Settings(BaseSettings):
    """Plan generation v2 environment surface."""

    # Which timeout fields were filled from the model profile vs set by an
    # operator. Populated by _derive_timeouts_from_model; see the note there for
    # why model_fields_set cannot answer this after the fact.
    _derived_timeout_values: dict[str, int] = PrivateAttr(default_factory=dict)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    # ── Required (no default — fail loud on startup if missing) ─────────────
    PLAN_V2_MODEL: str = Field(
        ...,
        description=(
            "Anthropic model ID for plan_v2. Production: claude-opus-4-7. "
            "Staging/dev may use claude-sonnet-4-6. No default — pin explicitly in .env."
        ),
    )

    # ── Startup LLM preflight (fail-fast on a misconfigured model/key) ───────
    # A phantom model like `claude-sonnet-4-8` or a bad/revoked ANTHROPIC_API_KEY
    # is otherwise accepted at config load and only fails when a doctor triggers
    # a real generation. When enabled, the app makes a 1-token validation call
    # against the CONFIGURED model at startup; a deterministic error (bad model /
    # bad key) fails the boot in production so a broken deploy never serves
    # traffic. Transient upstream errors (overload/timeout/network) do NOT block
    # boot. Set False to disable (e.g. an emergency restart during an Anthropic
    # outage where you must boot without the LLM).
    PLAN_V2_STARTUP_PREFLIGHT: bool = Field(
        default=True,
        description=(
            "Validate the configured LLM model + API key with a 1-token call at "
            "startup. Deterministic failures (bad model/key) block boot in "
            "production; transient upstream errors do not."
        ),
    )
    PLAN_V2_PREFLIGHT_TIMEOUT_SECONDS: int = Field(
        default=15,
        ge=3,
        le=60,
        description="Wall-clock timeout for the startup LLM preflight call.",
    )

    # THE AUTHOR'S EFFORT IS BOUNDED BY ITS DEADLINE ON ANTHROPIC. Measured
    # 2026-10-17 on staging by replaying the stored author request of job
    # 2b277bdf (uz-Cyrl, 88,837-char system, 9,547-char user turn) against
    # claude-opus-5-5 with adaptive thinking: effort high answered after 212 s
    # of silent reasoning and finished at 377 s; medium 98 s / 251 s; low
    # 14 s / 81 s. The author's dispatch deadline is what remains of the 240 s
    # budget after ASSESS (189-264 s on the same run), so high and medium can
    # never finish: 8 of 8 author calls timed out across two runs. The budget
    # (candidate_budget.effort_within_deadline) serves the highest effort whose
    # measured seconds, times the headroom, fit the deadline, and records the
    # cap. Whole-call seconds per effort; a low of 0 disables the bound (the
    # OpenAI path, whose reasoning is bounded by its own reasoning_effort
    # semantics, is never bounded here).
    PLAN_V2_ANTHROPIC_AUTHOR_SECONDS_LOW: int = Field(default=81, ge=0, le=3600, description="Measured whole-call seconds of the author at effort low on the pinned Anthropic model (0 disables the bound).")
    PLAN_V2_ANTHROPIC_AUTHOR_SECONDS_MEDIUM: int = Field(default=251, ge=0, le=3600, description="Measured whole-call seconds of the author at effort medium on the pinned Anthropic model.")
    PLAN_V2_ANTHROPIC_AUTHOR_SECONDS_HIGH: int = Field(default=377, ge=0, le=3600, description="Measured whole-call seconds of the author at effort high on the pinned Anthropic model.")
    # ASSESS, measured 2026-10-17 on claude-sonnet-5-5 (the stored en set-2 request, 885 words,
    # schema-guided, replayed; artifacts/claude-four-cases-c22): low 23 s / 4,117 output tokens /
    # 15 facts / 6 of 9 current medicines / 17 of 28 numeric sentences unquoted; medium 93 s /
    # 18,304 / 53 facts / 9 of 9 / 2 unquoted; high 180 s / 32,818 / 62 facts / 9 of 9 / 0.
    PLAN_V2_ANTHROPIC_ASSESS_SECONDS_LOW: int = Field(default=24, ge=0, le=3600, description="Measured whole-call seconds of the assessment at effort low on the pinned Anthropic model (0 disables the bound).")
    PLAN_V2_ANTHROPIC_ASSESS_SECONDS_MEDIUM: int = Field(default=93, ge=0, le=3600, description="Measured whole-call seconds of the assessment at effort medium on the pinned Anthropic model.")
    PLAN_V2_ANTHROPIC_ASSESS_SECONDS_HIGH: int = Field(default=180, ge=0, le=3600, description="Measured whole-call seconds of the assessment at effort high on the pinned Anthropic model.")
    PLAN_V2_EFFORT_DEADLINE_HEADROOM: float = Field(
        default=1.25,
        ge=1.0,
        le=2.0,
        description="Multiplier on the measured effort seconds before they must fit the stage deadline.",
    )

    # Extended-thinking switches (PLAN_V2_THINKING_ENABLED / _BUDGET_TOKENS) were
    # read only by the old engine's Anthropic adapter, which v2 does not carry;
    # declared here they claimed a behaviour nothing ran (SILENT-2). Reasoning
    # effort is per call (candidate_budget.thinking_effort).

    # ── Tunable (default OK) ────────────────────────────────────────────────
    # THE ONE ATTEMPT CLOCK (decision D-1). Read per call by
    # dispatch_budget.generation_deadline_seconds; declared here so a value
    # outside [250, 360] fails at boot and the name is a known engine setting.
    # 250 = dispatch_budget.GENERATION_DEADLINE_MIN_SECONDS (ASSESS minimum call +
    # every later reserve + finalization), pinned equal by
    # test_an_accepted_deadline_can_fund_every_stage.
    PLAN_V2_GENERATION_DEADLINE_SECONDS: int = Field(
        default=360,
        ge=250,
        le=360,
        description=(
            "Execution ceiling: seconds one submission may run, from admission "
            "(the deadline is stamped once and never renewed, v1188). The owner's "
            "240 s is the measured TARGET (dispatch_budget.GENERATION_SLO_SECONDS), "
            "reported on every job, not this kill clock. "
            "Every provider call, technical retry, rate-limit wait, repair and "
            "recheck, in every attempt, is cut to what remains of it. A stage it "
            "can no longer fund ends typed GENERATION_DEADLINE_REACHED and is "
            "delivered to the doctor as a draft (NEVER-FAIL), never parked."
        ),
    )
    PLAN_V2_OUTCOME_TIMEOUT_SECONDS: int | None = Field(
        default=None,
        ge=60,
        le=780,
        description=(
            "Worker hard ceiling per job (asyncio.wait_for in jobs/worker.py). "
            "DEFAULT (unset) is DERIVED from the configured model's measured "
            "latency profile via timeout_profile_for() — Opus 720s, Sonnet 600s "
            "(element 0 of _TIMEOUT_PROFILE_*) — so it can never be silently "
            "mismatched to the running model. An "
            "explicit env value overrides the derivation. "
            "Above this → JOB_TIMEOUT, and the whole job is discarded. Sized from "
            "REAL production data: on claude-sonnet-4-6 a comprehensive generation "
            "runs a median 423s / p90 509s / max 517s end-to-end (LLM ~245s + "
            "evidence retrieval + safety), so 540 left only ~20-30s of margin and "
            "the tail hit JOB_TIMEOUT. Sonnet's 600 fits that p90 with margin. Opus "
            "is slower per token and carries 720 (see _TIMEOUT_PROFILE_OPUS and the "
            "inversion note above); the field ceiling is le=780, not 600. Must "
            "be >= PLAN_V2_PROVIDER_TIMEOUT_SECONDS + _OUTCOME_DOWNSTREAM_RESERVE_S "
            "so one bounded LLM call plus the downstream pipeline fits under the "
            "watchdog — enforced by _validate_timeout_budget. NOTE: the old "
            "'>= 2 * provider' rule assumed two full LLM calls fit in one attempt; "
            "live data shows a single comprehensive call already uses most of the "
            "budget, so that assumption is retired."
        ),
    )
    PLAN_V2_PROVIDER_TIMEOUT_SECONDS: int | None = Field(
        default=None,
        ge=30,
        le=720,
        description=(
            "DEFAULT (unset) is DERIVED from the configured model's profile via "
            "timeout_profile_for() (Opus 300s, Sonnet 480s); an env value overrides "
            "it. The Opus 300s ceiling sits above the model's throughput limit "
            "(300s × 72 tok/s ≈ 21.6k tokens, ~3x the largest observed plan) so a "
            "valid call is never aborted — it only fires on a genuine stall. "
            "Per-LLM-call wall-clock deadline. Enforced by the provider via "
            "asyncio.wait_for (AnthropicLLMProvider.call_with_tool) and raised as a "
            "retryable TimeoutError — NOT via the SDK client `timeout`, which on a "
            "streaming request is only a per-read socket timeout that the API's "
            "keep-alive pings reset, so it never bounds a long/stalled generation. "
            "This is HANG INSURANCE, not a tight bound: LIVE-MEASURED, a real "
            "comprehensive call on claude-sonnet-4-6 is ~245s (up to ~330s on heavier "
            "cases), so 480 leaves ample headroom and only fires on a genuine stall — "
            "it must never abort valid work. (The earlier 200s default, proposed by "
            "three audits, would have aborted the measured 245-268s calls; corrected "
            "here.) Must be <= PLAN_V2_OUTCOME_TIMEOUT_SECONDS - "
            "_OUTCOME_DOWNSTREAM_RESERVE_S so one bounded call plus the downstream "
            "pipeline (evidence + safety) fits under the job watchdog."
        ),
    )
    # The clinician-approved clinical policy the three layers are graded
    # against, as JSON. There is deliberately no default: a bundle this code
    # invented would be clinical policy nobody signed, and the factory refuses
    # rather than falling back to one.
    PLAN_V3_POLICY_BUNDLE: str = Field(
        default="",
        description=(
            "Versioned clinical policy bundle (JSON) for the three-layer "
            "pipeline. Required: no plan is generated without it."
        ),
    )
    PLAN_V3_APPROVED_POLICY_HASH: str = Field(
        default="",
        description=(
            "Canonical SHA-256 of the physician-approved policy bundle. "
            "Required outside isolated development/test environments. "
            "Set only after documented clinical approval of that exact bundle."
        ),
    )
    PLAN_V3_EVIDENCE_DEADLINE_SECONDS: int = Field(
        default=60,
        ge=5,
        le=300,
        description=(
            "Total wall-clock allowance for evidence retrieval, including all batches "
            "and source retries. Also bounded by the remaining generation deadline "
            "and worker lease, reserving time for authoring and verification."
        ),
    )
    PLAN_V2_DRUG_LABEL_SOURCE_ENABLED: bool = Field(
        default=True,
        description=(
            "Read the regulatory drug labels (openFDA, public domain) for the adverse-event, "
            "interaction and medication-precaution safety questions that name drugs "
            "(infrastructure/drug_label_source.py). The first real call is verified at the "
            "milestone run."
        ),
    )
    OPENFDA_API_KEY: str | None = Field(
        default=None,
        description="Optional openFDA key (raises the per-IP daily limit); never required.",
    )
    PLAN_V3_MAX_EVIDENCE_QUERIES: int = Field(
        default=8,
        ge=1,
        le=24,
        description=(
            "Distinct PubMed searches one generation may run. Required questions are "
            "kept first and the rest disclosed. A cost bound, not a clinical rule; "
            "provisional until the P1-T14 measurement."
        ),
    )
    PLAN_GENERATION_MAX_MANUAL_RETRIES: int = Field(
        default=2,
        ge=0,
        le=10,
        description=(
            "How many times a doctor may retry one technically failed generation "
            "(POST /api/plans/jobs/{id}/retry). Each retry resumes the same job "
            "from its checkpoint, so completed layers are not bought again."
        ),
    )

    # ── Registry semantic retrieval (embeddings over the internal registry) ──
    PLAN_GENERATION_EMBEDDING_MODEL: str = Field(
        # SILENT-1: the default was "" and no deployment set it, so the measured
        # vector-first ranking never ran (lexical-only, swallowed). The default is
        # the MEASURED, ADMITTED model: text-embedding-3-small embedded all 2,461
        # registry rows on the admitted OpenAI account on 2026-10-05 (ledgered,
        # $0.0095) and ranked hit@5 43/44 vs lexical 33/44 on 44 blind-judged
        # needs (ledger/decisions.md RETRIEVAL-RANKING).
        default="text-embedding-3-small",
        max_length=80,
        description=(
            "Embedding model id on the admitted OpenAI account. Default: the model "
            "measured on 2026-10-05 (ledger/decisions.md RETRIEVAL-RANKING). Empty "
            "disables the paid embedding provider; registry search then runs by "
            "names only and says so (doctor finding, operator alert, /health)."
        ),
    )
    PLAN_GENERATION_EMBEDDING_USD_PER_MTOK: float | None = Field(
        default=None,
        ge=0,
        description=(
            "Vendor list price of the embedding model, USD per million input tokens. "
            "Unset: the measured price of the default model "
            "(embedding_provider.MEASURED_EMBEDDING_USD_PER_MTOK); any other model's "
            "cost is recorded as unknown (NULL) and warned, never a guessed rate."
        ),
    )
    PLAN_GENERATION_EMBEDDING_REFRESH_INTERVAL_SECONDS: int = Field(
        default=900,
        ge=60,
        le=86_400,
        description=(
            "How often each worker process checks the stored registry vectors and "
            "embeds the rows whose search document changed (incremental, ledgered, "
            "single-flight across processes, bounded by the embedding-run cap). An "
            "operations interval, not a clinical rule."
        ),
    )
    PLAN_GENERATION_EMBEDDING_FIXTURE: bool = Field(
        default=False,
        description=(
            "Development/test only: embed with deterministic local vectors "
            "(no network, no cost, not semantic). Refused outside development/test."
        ),
    )
    # OWNER EXPERIMENT (2026-10-16, generation_strategy.py): the synthetic patients a
    # STAGING deployment may run `single_llm` for. Empty (the default) admits the
    # experiment nowhere; production never reads it (resolve_strategy refuses off
    # staging before the list is consulted).
    PLAN_GENERATION_EXPERIMENT_PATIENT_IDS: str = Field(
        default="",
        description="Comma-separated synthetic patient ids allow-listed for the single_llm experiment on staging.",
    )
    PLAN_GENERATION_RETRIEVAL_TOP_K: int = Field(
        default=5,
        ge=1,
        le=20,
        description=(
            "Registry candidates returned per need by hybrid retrieval. A prompt-size "
            "bound, not a clinical rule. Measured 2026-10-05 (text-embedding-3-small, "
            "44 needs judged blind, vector-first ranking): a relevant row in the top 5 "
            "for 43/44 needs (44/44 counting borderline), top 10 for 44/44; one "
            "candidate is ~260-320 prompt tokens."
        ),
    )

    @model_validator(mode="after")
    def _refuse_fixture_embeddings_outside_development(self) -> "PlanV2Settings":
        from app.core.deployment_class import real_deployment

        if self.PLAN_GENERATION_EMBEDDING_FIXTURE and real_deployment():
            raise ValueError(
                "PLAN_GENERATION_EMBEDDING_FIXTURE is only valid when DEPLOYMENT_CLASS is "
                "local or test: fixture vectors are not semantic and would rank "
                "registry candidates for a patient by hash."
            )
        return self

    @model_validator(mode="after")
    def _derive_timeouts_from_model(self) -> "PlanV2Settings":
        """Fill any UNSET (None) timeout from the configured model's latency
        profile, so the budget tracks the running model instead of a stale
        constant. Runs BEFORE _validate_timeout_budget (definition order) so the
        nesting invariant is checked on the final, resolved values. An explicit
        env value (non-None) is honored verbatim — ops override wins.
        """
        outcome, provider = timeout_profile_for(self.PLAN_V2_MODEL)
        # Record what was DERIVED, here, while we still know. `model_fields_set`
        # cannot answer this afterwards: assigning below adds the field to it, so
        # every deployment would look like an explicit operator override. That is
        # not hypothetical — it silently disabled the derive-from-running-model
        # path on production (observed 2026-07-26: budget_source read
        # "env_override" while no PLAN_V2_*_TIMEOUT_SECONDS app setting existed).
        # The VALUE produced is recorded, not just the field name. Comparing a
        # later reading against `timeout_profile_for(PLAN_V2_MODEL)` instead
        # misfires the moment the model changes at runtime: the stored number
        # legitimately came from the previous model and would be misread as a
        # hand-assigned override.
        derived: dict[str, int] = {}
        if self.PLAN_V2_OUTCOME_TIMEOUT_SECONDS is None:
            self.PLAN_V2_OUTCOME_TIMEOUT_SECONDS = outcome
            derived["PLAN_V2_OUTCOME_TIMEOUT_SECONDS"] = outcome
        if self.PLAN_V2_PROVIDER_TIMEOUT_SECONDS is None:
            self.PLAN_V2_PROVIDER_TIMEOUT_SECONDS = provider
            derived["PLAN_V2_PROVIDER_TIMEOUT_SECONDS"] = provider
        self._derived_timeout_values = dict(derived)
        return self

    @property
    def derived_timeout_fields(self) -> frozenset[str]:
        """Timeout fields filled from the model profile rather than by an operator.

        A field NOT in here was set explicitly in the environment, and an
        explicit human decision must never be silently re-derived.
        """
        return frozenset(self._derived_timeout_values)

    def was_assigned_after_derivation(self, field: str) -> bool:
        """True when `field` holds a value nobody derived — an ops hot-patch.

        Exact, not inferred: compares against the number derivation actually
        produced, so changing PLAN_V2_MODEL at runtime cannot be mistaken for a
        hand-assigned deadline.
        """
        if field not in self._derived_timeout_values:
            return False
        return getattr(self, field, None) != self._derived_timeout_values[field]

    @model_validator(mode="after")
    def _validate_timeout_budget(self) -> "PlanV2Settings":
        """The deadlines must nest so one bounded LLM call plus the surrounding
        pipeline fits under the job watchdog:

            provider  <=  outcome - downstream_reserve

        LIVE production data drives this: a single comprehensive generation on
        claude-sonnet-4-6 already uses most of the budget (LLM ~245s + ~150s
        pipeline ≈ the 423s median), so the retired '>= 2 * provider' rule — which
        assumed TWO full LLM calls fit in one attempt — is false here and would have
        forced an unreachably-large watchdog. Fail loud at startup rather than
        silently timing out or aborting valid plans in production.
        """
        # THE WATCHDOG OUTLASTS THE GENERATION DEADLINE (C6-2). Every provider call
        # is cut to the one generation deadline; a watchdog shorter than that plus
        # the finalization tail kills, as JOB_TIMEOUT, a job whose paid calls the
        # deadline would have let finish.
        from app.features.plan_generation.application.dispatch_budget import (
            GENERATION_FINALIZATION_TAIL_SECONDS,
            generation_deadline_seconds,
        )

        floor = int(generation_deadline_seconds() + GENERATION_FINALIZATION_TAIL_SECONDS)
        if self.PLAN_V2_OUTCOME_TIMEOUT_SECONDS < floor:
            raise ValueError(
                f"PLAN_V2_OUTCOME_TIMEOUT_SECONDS ({self.PLAN_V2_OUTCOME_TIMEOUT_SECONDS}s) must be >= the "
                f"generation deadline plus its finalization tail ({floor}s)."
            )
        provider_ceiling = self.PLAN_V2_OUTCOME_TIMEOUT_SECONDS - _OUTCOME_DOWNSTREAM_RESERVE_S
        if self.PLAN_V2_PROVIDER_TIMEOUT_SECONDS > provider_ceiling:
            raise ValueError(
                "PLAN_V2_PROVIDER_TIMEOUT_SECONDS "
                f"({self.PLAN_V2_PROVIDER_TIMEOUT_SECONDS}s) must be <= "
                f"PLAN_V2_OUTCOME_TIMEOUT_SECONDS - {_OUTCOME_DOWNSTREAM_RESERVE_S} "
                f"({provider_ceiling}s) so one bounded LLM call plus the downstream "
                "pipeline (evidence retrieval + safety gate) fits under the job "
                "watchdog instead of being killed mid-pipeline as JOB_TIMEOUT."
            )
        return self


# Engine settings read straight from the environment rather than through a
# settings model (read per call, so an incident can change them without a
# redeploy). Listed so a misspelt name is reported, not silently ignored.
DIRECT_ENVIRONMENT_NAMES = frozenset(
    {
        "PLAN_V2_RATE_LIMIT_RETRY_ATTEMPTS",
        "PLAN_V2_RATE_LIMIT_RETRY_BUDGET_SECONDS",
        "PLAN_GENERATION_MAX_INPUT_TOKENS",
        "PLAN_GENERATION_MAX_OUTPUT_TOKENS",
        "PLAN_GENERATION_MAX_COST_USD",
        "PLAN_GENERATION_MAX_INFLIGHT_PER_CLINIC",
    }
)
_ENGINE_ENVIRONMENT_PREFIXES = ("PLAN_V2_", "PLAN_V3_", "PLAN_GENERATION_")


def unknown_engine_environment_names(environ: Any = None) -> list[str]:
    """Engine-prefixed environment names that nothing reads (ledger RC-4, OM-21).

    A spend cap or retry bound set as `PLAN_GENERATION_MAX_COST_UDS` was simply
    ignored and the default applied, with nothing to say so. Every name under
    the engine's prefixes must be a settings field or a direct read listed
    above; anything else is a typo or a retired knob, and is reported at
    settings load.
    """
    import os

    from app.core.config import Settings

    environ = os.environ if environ is None else environ
    known = set(PlanV2Settings.model_fields) | set(Settings.model_fields) | DIRECT_ENVIRONMENT_NAMES
    return sorted(
        name
        for name in environ
        if name.startswith(_ENGINE_ENVIRONMENT_PREFIXES) and name not in known
    )


def _report_unknown_environment_names() -> list[str]:
    import logging

    unknown = unknown_engine_environment_names()
    if unknown:
        logging.getLogger(__name__).error(
            "plan_settings_unknown_environment_names names=%s - not read by any setting; "
            "check for a misspelt name",
            ",".join(unknown),
        )
    return unknown


@lru_cache(maxsize=1)
def get_plan_v2_settings() -> PlanV2Settings:
    """Cached settings accessor.

    Cache invalidates on process restart, which is exactly when .env reloads.
    Tests that need a fresh value should call `get_plan_v2_settings.cache_clear()`.
    """
    settings = PlanV2Settings()  # type: ignore[call-arg]
    _report_unknown_environment_names()
    return settings
