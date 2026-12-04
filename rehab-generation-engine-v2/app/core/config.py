import os
from functools import lru_cache
from datetime import datetime, timedelta, timezone
from typing import Literal

from dotenv import load_dotenv
from pydantic import AliasChoices, Field, SecretStr, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# The optional file that supplies configuration on top of the real process
# environment. Defaults to the usual project-local ".env"; set
# MYREHAB_ENV_FILE="" to disable the file entirely.
#
# BOTH readers below must use this ONE value. There are two independent
# channels that open the file -- `load_dotenv()` here, and `env_file` in
# `model_config` -- and hardcoding ".env" in each made test results depend on
# an untracked, per-developer file:
#
#   `reload(app.core.config)` re-executes `load_dotenv()`, which repopulates
#   os.environ from .env and silently defeats the
#   `patch.dict(os.environ, ..., clear=True)` that config tests rely on to
#   control their inputs. Ten tests in tests/unit failed locally and passed in
#   CI purely because CI has no .env (verified 2026-08-31).
#
# Reading it from the environment on every import is what makes it survive
# `reload()`; a one-time patch would not. tests/conftest.py sets
# MYREHAB_ENV_FILE="" so the suite is hermetic and matches CI.
#
# Production is unaffected: Azure App Service injects real environment
# variables and ships no .env (it is in .dockerignore), so this resolves to a
# file that does not exist either way.
ENV_FILE = os.getenv("MYREHAB_ENV_FILE", ".env") or None

if ENV_FILE:
    load_dotenv(ENV_FILE)


# --- Production safety guard helpers ---------------------------------------
# Used by Settings._enforce_production_safety to evaluate the cross-field
# invariants that have no single-field validator. Kept at module scope so the
# thresholds/vocabularies are easy to find and adjust.
_TRUTHY = {"1", "true", "yes", "on"}
_FALSEY = {"0", "false", "no", "off"}
# Catch-all CORS regexes that would match ANY Origin -- unsafe in production.
_CATCH_ALL_ORIGIN_REGEXES = {".*", ".+", "*", "^.*$", "^.+$", "(.*)", "^.*", ".*$"}
# Hard ceiling on access-token lifetime in production. 24h is already generous
# for a short-lived access token; raise this constant if a deployment must.
_MAX_PROD_ACCESS_TOKEN_MINUTES = 1440


def _is_truthy(value: str) -> bool:
    return value.strip().lower() in _TRUTHY


def _is_falsey(value: str) -> bool:
    return value.strip().lower() in _FALSEY


def _is_catch_all_origin_regex(value: str) -> bool:
    return value.strip() in _CATCH_ALL_ORIGIN_REGEXES


# The deployment labels this application knows (HX L-25/L-26). Anything else
# refuses to boot: a mis-cased "Production" used to skip the production safety
# guard (is_production compares exactly) while the policy loader lowercased it
# and treated the same process as production, and "local" admitted an unsigned
# clinical policy no deployment had approved.
KNOWN_ENVIRONMENTS: tuple[str, ...] = ("development", "test", "testing", "staging", "production")


from app.core.deployment_class import real_deployment as _real_deployment  # noqa: E402


class Settings(BaseSettings):
    # --- Environment (must be first for validators that depend on it) ---
    ENVIRONMENT: str = Field(default="production")
    # How strictly this process behaves (app/core/deployment_class.py):
    # local | test | staging | production; staging and production are real
    # deployments. REQUIRED: a process without it refuses to start (S1/ENV-1).
    DEPLOYMENT_CLASS: str = Field(default="")
    # Set by the deployment (compose env / app.env), never by a developer:
    # this process is a deployed service. A deployed service must carry the
    # label staging or production (`_refuse_development_label_when_deployed`).
    # Staging ran ENVIRONMENT=development for weeks and every label-keyed gate
    # treated it as a laptop; this flag is the reliable "deployed" signal that
    # local runs and the test suite never set.
    DEPLOYED: bool = Field(default=False)

    # Explicit private POSIX mounts; no public-alias fallback.
    NATIVE_MEDIA_SOURCE_ROOT: str = Field(default="")
    NATIVE_MEDIA_OBJECT_ROOT: str = Field(default="")

    @field_validator("DEPLOYMENT_CLASS")
    @classmethod
    def validate_deployment_class(cls, v: str) -> str:
        from app.core.deployment_class import require_declared_deployment_class

        return require_declared_deployment_class(v)

    @field_validator("ENVIRONMENT")
    @classmethod
    def validate_environment(cls, v: str) -> str:
        if v not in KNOWN_ENVIRONMENTS:
            raise ValueError(
                f"ENVIRONMENT={v!r} is not one of {list(KNOWN_ENVIRONMENTS)} (exact, lower case). "
                "Set it truthfully: an unknown label cannot be told apart from production "
                "by every check that reads it."
            )
        return v

    # Read-only reviewer workspaces. Disabled unless explicitly enabled and
    # mapped to approved reviewer accounts through deployment configuration.
    # Phone values stay in Azure app settings, never in source control.
    WORKSPACE_ACCESS_ENABLED: bool = Field(default=False)
    # Separate staging-only administrator opt-in, enforced by host workspace access.
    WORKSPACE_SYSTEM_ADMIN_ACCESS_ENABLED: bool = Field(default=False)
    WORKSPACE_ACCESS_DOCTOR_PHONE: str = Field(default="")
    WORKSPACE_ACCESS_GP_PHONE: str = Field(default="")
    WORKSPACE_ACCESS_CLINIC_ADMIN_PHONE: str = Field(default="")
    WORKSPACE_ACCESS_NURSE_PHONE: str = Field(default="")
    WORKSPACE_ACCESS_PATIENT_PHONE: str = Field(default="")
    WORKSPACE_ACCESS_CAREGIVER_PHONE: str = Field(default="")
    WORKSPACE_ACCESS_SYSTEM_ADMIN_PHONE: str = Field(default="")

    # Build provenance: the git commit the running image was built from, baked in
    # at docker build time (Dockerfile ARG -> ENV, fed by the deploy workflow).
    # Defaults to "unknown" for local/dev runs where no build arg was passed.
    # Surfaced by /health ONLY to internal-probe callers -- see the L-01 note there.
    GIT_COMMIT_SHA: str = Field(default="unknown")

    # =====================================================================
    # SECRETS - REQUIRED from .env only (no defaults).
    # Boss directive: "barcha secret kalitlar .env.example ga qo'shilishi va
    # to'liq .env dan olinishi kerak, default qiymatlar qo'shilmasin"
    # Missing values => Pydantic ValidationError on startup (fail loud).
    # =====================================================================

    # JWT signing
    SECRET_KEY: str = Field(
        ..., description="JWT signing key; generate with: openssl rand -hex 32 (min 32 chars)."
    )
    ALGORITHM: str = Field(default="HS256")
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=1440)
    LEGACY_UNTYPED_ACCESS_TOKENS_UNTIL: datetime | None = Field(
        default=None,
        description=(
            "Temporary UTC cutoff for accepting pre-release JWT access tokens without a type "
            "claim. Leave unset to reject them. In production it may not exceed one configured "
            "access-token lifetime from process startup."
        ),
    )

    # HIPAA PHI Encryption (164.312(a)(2)(iv))
    ENCRYPTION_KEY_V1: str = Field(
        ...,
        description="Fernet encryption key for PHI fields. Generate with: python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'",
    )
    ENCRYPTION_KEY_V2: str = Field(
        default="",
        description=(
            "Optional V2 Fernet key for key rotation (MultiFernet). "
            "When set, new PHI data is encrypted with V2; existing data encrypted with V1 "
            "remains decryptable. Run scripts/rotate_phi_encryption.py to re-encrypt all rows "
            "to V2, then remove ENCRYPTION_KEY_V1 to complete rotation. "
            "Generate: python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'"
        ),
    )
    BLIND_INDEX_KEY_V1: str = Field(
        ...,
        description=(
            "Independent 256-bit HMAC key for versioned PHI blind indexes. "
            "Generate with the same command as a Fernet key; never reuse an encryption key."
        ),
    )

    # Evidence Ledger HMAC signing (HIPAA audit integrity)
    MYREHAB_SIGNING_KEY_V1: str = Field(
        ...,
        description="HMAC-SHA256 signing key for EvidenceLedger. Generate with: openssl rand -hex 32",
    )
    MYREHAB_SIGNING_KEY_V2: str = Field(
        default="",
        description="Optional V2 HMAC signing key for key rotation. Empty = single-key mode.",
    )

    # Plan artifact approval signing (audit R8). HMAC-SHA256 key for
    # `plan_body.artifact_signature`; without it the signature is an unkeyed hash
    # anyone with database write access can recompute. Required in
    # staging/production (see `_require_artifact_signing_key`).
    ARTIFACT_SIGNING_KEY: SecretStr | None = Field(
        default=None,
        description="HMAC key (>= 32 bytes) signing plan artifacts. Generate with: openssl rand -hex 32",
    )

    # Cron endpoint protection
    CRON_SECRET: str = Field(
        ...,
        description="Shared secret for internal cron endpoints (X-Cron-Secret header). Generate with: openssl rand -hex 32",
    )

    # Plan-generation job retention (background_scheduler plan_job_retention).
    # Terminal jobs (approved/rejected/failed/cancelled) are purged after
    # TERMINAL_RETENTION_DAYS; abandoned 'succeeded' drafts after
    # ABANDONED_DRAFT_DAYS (must be >= terminal). Tunable, never hardcoded.
    PLAN_JOB_TERMINAL_RETENTION_DAYS: int = Field(
        default=90,
        ge=1,
        description="Days to keep terminal plan-generation jobs before purge.",
    )
    PLAN_JOB_ABANDONED_DRAFT_DAYS: int = Field(
        default=180,
        ge=1,
        description="Days to keep an unapproved (succeeded) draft job before purge.",
    )

    # Database
    DATABASE_URL: str = Field(
        ...,
        description="SQLAlchemy database URL. Example: postgresql://user:pass@host:5432/myrehab",
    )

    # Run every generation stage from local fixtures instead of a vendor.
    #
    # The product could not previously be started without a paid account, so the
    # ordinary work of a local environment — click through Rehab Input, watch
    # progression, read the plan, repeat in four languages and three viewports —
    # cost money per attempt. With this on, `build_llm_provider` returns
    # `FixtureLLMProvider`, which answers from recorded calls where it has them
    # and from each stage's own tool schema where it does not, and never opens a
    # socket. Everything it produces is stamped `provider="local-fixture"` at
    # zero cost, so a fixture-built plan is identifiable in the job row rather
    # than passing for a generated one.
    #
    # `validate_fixture_mode` refuses to construct a configuration with this on
    # outside development or test, so setting it in a production environment is
    # a startup failure rather than a silent downgrade to fake plans.
    LLM_FIXTURE_MODE: bool = Field(
        default=False,
        description=(
            "Development only. Answer generation stages from local fixtures "
            "instead of a vendor provider. Refused outside development/test."
        ),
    )
    LLM_FIXTURE_DIR: str = Field(
        default="",
        description=(
            "Directory of exported generation recordings the fixture provider "
            "replays before falling back to schema synthesis."
        ),
    )

    # AI provider keys
    ANTHROPIC_API_KEY: str = Field(
        default="",
        description=(
            "Anthropic key. The rehab-plan engine uses it only when PLAN_LLM_PROVIDER="
            "anthropic; otherwise it is not required to start (LM-23)."
        ),
    )
    # WHICH VENDOR AUTHORS A PLAN IS CONFIGURATION, NEVER INFERRED (owner
    # decision 2026-10-12). Staging carried ANTHROPIC_API_KEY and OPENAI_API_KEY
    # together; the vendor that runs must not depend on which keys happen to be
    # set. One vendor per process, primary only: when the selected vendor is
    # unavailable the job fails closed, never on another vendor.
    ANTHROPIC_WORKSPACE_ID: str = Field(default="")
    PLAN_LLM_FALLBACK_PROVIDER: Literal["", "openai"] = Field(
        default="", description="Optional OpenAI failover before generation, never a replay of a paid stage."
    )
    PLAN_LLM_PROVIDER: Literal["openai", "anthropic"] = Field(
        default="openai",
        description=(
            "The ONE vendor the rehab-plan engine dispatches to: 'openai' (Responses, "
            "Luna/Terra/Sol tiers) or 'anthropic' (Claude: ASSESS and VERIFY on "
            "claude-sonnet-5-5, AUTHOR on claude-opus-5-5). Its API key must be set; "
            "llm_provider_configs rows of any other vendor are ignored. The signed "
            "policy bundle must carry a provider_privacy_policies entry for it."
        ),
    )
    OPENAI_API_KEY: str = Field(
        default="",
        description="OpenAI API key - used for both embeddings (text-embedding-3-small) and plan-generation failover (gpt-5.4). Optional - leave empty to disable both OpenAI paths.",
    )
    GOOGLE_GEMINI_API_KEY: str = Field(
        default="",
        # ACCEPTS BOTH NAMES. Production had the key set as GOOGLE_API_KEY while
        # this field only read GOOGLE_GEMINI_API_KEY, so the setting was silently
        # empty and the env bootstrap path for Gemini could never work. It went
        # unnoticed because GeminiLLMProvider takes its key from the
        # llm_provider_configs row (api_key=key, with no env fallback like the
        # other providers), so nothing ever consulted this value. GOOGLE_API_KEY
        # is the name Google's own console hands you, so it is the more likely
        # thing an operator sets - accept it rather than require the longer name.
        validation_alias=AliasChoices("GOOGLE_GEMINI_API_KEY", "GOOGLE_API_KEY"),
        description=(
            "Google Gemini API key for plan-generation failover. Accepts either "
            "GOOGLE_GEMINI_API_KEY or GOOGLE_API_KEY. Optional - leave empty to "
            "disable the Gemini leg."
        ),
    )
    OPENAI_GENERATION_MODEL: str = Field(
        default="gpt-5.4",
        description="OpenAI model for plan generation fallback. gpt-5.4 has stronger medical reasoning + larger output budget than gpt-4.1; required to fully populate diet_plan and supplement_interactions.",
    )
    OPENAI_REHAB_AUTHOR_MODEL: Literal["", "gpt-6-sol"] = Field(
        default="",
        description="Optional rehabilitation authoring model trial; empty preserves existing stage routing. Assessment, verification, clinical contracts and retry limits remain unchanged.",
    )
    OPENAI_REHAB_AUTHOR_FAST_ENABLED: bool = Field(
        default=False,
        description=(
            "Opt in to paid Fast processing for supported OpenAI rehabilitation authoring calls. "
            "Preserves models, prompts, verification and retry limits; default leaves the tier omitted."
        ),
    )
    OPENAI_REHAB_FAST_ENABLED: bool = Field(
        default=False,
        description=(
            "Opt in to paid Fast processing for the three rehabilitation LLM layers. "
            "Same models and clinical contracts; actual returned tier is recorded and priced."
        ),
    )
    GEMINI_GENERATION_MODEL: str = Field(
        # An ALIAS, not a pinned version. On 2026-07-22 every pinned Gemini 2.x
        # model was retired at once - gemini-2.0-flash, gemini-2.0-flash-lite,
        # gemini-2.5-flash and gemini-2.5-pro all returned 404 "no longer
        # available", including this field's previous default. A pinned default
        # is a dated landmine: it works until Google retires it, then any deploy
        # that does not override it fails at the first plan generation.
        # `-latest` tracks the current generation instead. Pro tier: this
        # authors clinical plans when the chain reaches it.
        default="gemini-pro-latest",
        description=(
            "Gemini model for plan-generation failover. Prefer a '-latest' alias "
            "over a pinned version - Google retires pinned Gemini models."
        ),
    )
    # DERIVED FROM THE ATTEMPT DEADLINE (decision D-1; V2-C85, C8-5, OM-20).
    # This is the routed leaf's ceiling for one request. Every request is
    # already cut to what remains of the one attempt clock (dispatch_budget), so
    # the ceiling IS that clock (routed_leaf_ceiling_seconds): unset, it equals
    # PLAN_V2_GENERATION_DEADLINE_SECONDS (default 360 s ceiling; 240 s is the target); a value set here may
    # only lower it, never raise it past the attempt. It also bounds how long a
    # call row without a recorded deadline is presumed in flight
    # (unresolved_dispatch.unrecorded_deadline_seconds): at 1080 s a patient
    # whose run ended stayed locked for 18 minutes. Its history (90 -> 300 ->
    # 660 -> 1080 -> 180 s) was a fixed number chasing per-language stage
    # deadlines; there is no second number any more.
    LLM_TIMEOUT_OPENAI: int | None = Field(
        default=None,
        ge=10,
        le=360,
        description=(
            "OpenAI client CEILING (seconds) for one plan-generation request. "
            "Unset (the default) it is the attempt deadline "
            "(PLAN_V2_GENERATION_DEADLINE_SECONDS, 360 s ceiling); a value set here can "
            "only lower it. The effective deadline of a call is min(request "
            "deadline, this ceiling) - see openai_provider._effective_deadline_s - "
            "and every request deadline is already what remains of its attempt."
        ),
    )
    LLM_TIMEOUT_GEMINI: int = Field(
        default=660,
        description=(
            "Gemini client CEILING (seconds). Upper bound only — the effective "
            "deadline is min(LLMRequest.deadline_s, this). At the previous 90s a "
            "Gemini failover could not finish ANY real plan (en/ru/uz take "
            "206-235s), so the last link in the failover chain was decorative."
        ),
    )

    # SMS provider (Eskiz) - credentials are secrets but OPTIONAL at startup:
    # SMS delivery is enabled via SMS_ENABLED. If enabled without valid
    # creds, EskizSMSProvider will fail at first send (not at startup).
    ESKIZ_EMAIL: str = Field(
        default="",
        description="Eskiz account email (login endpoint). REQUIRED when SMS_ENABLED=true.",
    )
    ESKIZ_PASSWORD: str = Field(
        default="",
        description="Eskiz account password (login endpoint). REQUIRED when SMS_ENABLED=true.",
    )

    # SMS provider (TextUp) - secrets, OPTIONAL at startup like Eskiz.
    # Required only when SMS_ENABLED=true AND SMS_PROVIDER=textup; the provider
    # fails at first send (not at startup) if missing.
    TEXTUP_EMAIL: str = Field(
        default="",
        description="TextUp account email (login). REQUIRED when SMS_ENABLED=true and SMS_PROVIDER=textup.",
    )
    TEXTUP_PASSWORD: str = Field(
        default="",
        description="TextUp account password (login). REQUIRED when SMS_ENABLED=true and SMS_PROVIDER=textup.",
    )

    # =====================================================================
    # CONFIG (non-secret) - may keep defaults; still listed in .env.example.
    # =====================================================================

    # --- Server ---
    HOST: str = Field(default="0.0.0.0")
    PORT: int = Field(default=8001)
    DEBUG: bool = Field(default=False)

    # --- Database options ---
    DB_SSLMODE: str = Field(
        default="prefer",
        description="PostgreSQL sslmode: disable|allow|prefer|require|verify-ca|verify-full",
    )

    # --- NCBI / PubMed ---
    # P1-2 FIX: NCBI E-utilities compliance (free key from ncbi.nlm.nih.gov/account)
    NCBI_API_KEY: str = Field(
        default="",
        description="NCBI API key for PubMed (10 req/s vs 3 req/s without). Optional but recommended.",
    )
    NCBI_EMAIL: str = Field(default="admin@uzcure.com", description="Required by NCBI usage policy")
    NCBI_TOOL: str = Field(default="myrehab", description="Required by NCBI usage policy")

    # --- LLM Model Names (A-01: single source of truth) ---
    CLAUDE_MODEL: str = Field(
        default="claude-opus-4-7",
        description=(
            "Claude model for plan generation. Default is claude-opus-4-7 - the strongest "
            "medical-accuracy model (required for 90%+ clinical accuracy target). "
            "Override via env CLAUDE_MODEL only if a newer Opus variant is released."
        ),
    )
    LLM_SUBTASK_MODEL: str = Field(
        default="claude-sonnet-4-6",
        description=(
            "Model for NON-PLAN LLM sub-tasks routed through the legacy llm_router "
            "(patient-education text, board-prep, support replies, news summaries, "
            "synthetic case generation, translation backfills). These are not the "
            "clinical plan-generation path (that uses PLAN_V2_MODEL via the plan_v2 "
            "provider and is unaffected), so they run on Sonnet instead of the Opus "
            "output premium — a deliberate cost/quality tier. Single source of truth: "
            "every sub-task passes this as model_override so a new sub-task can't "
            "silently default back to Opus (guarded by "
            "tests/unit/test_subtask_model_tiering.py)."
        ),
    )

    # --- PreFlight LLM Classification ---
    PREFLIGHT_TIMEOUT: int = Field(
        default=60,
        description="Base timeout (seconds) for PreFlight LLM classification. "
        "Complex polypharmacy cases need 30-45s; 60s provides headroom for "
        "cold starts and high load. Override via env PREFLIGHT_TIMEOUT.",
    )

    # --- Claude LLM Timeout ---
    # Read by the plan engine's Claude adapter as an upper bound only: the
    # ceiling of one request is min(this, the attempt deadline), exactly as
    # LLM_TIMEOUT_OPENAI is for the OpenAI adapter.
    # Claude Opus needs the most time. A safety-floor / HARD_RESTRICT plan with
    # 8192 output tokens streams at ~30-50 tok/s on Opus 4.7 = 165-275s; large
    # detailed plans push higher. 300s is the practical floor; tool-use rounds
    # use a separate cumulative timeout (`CLAUDE_TOOL_CUMULATIVE_TIMEOUT`).
    LLM_TIMEOUT_CLAUDE: int = Field(
        default=300,
        description="Claude API timeout in seconds. Single-shot generation may use ~165-275s on long outputs; 300s leaves margin.",
    )

    # --- LLM Retry Configuration ---
    # LLM_MAX_RETRIES / LLM_RETRY_BACKOFF_BASE / LLM_RETRY_BACKOFF_MULTIPLIER
    # were deleted (ledger RC-4, OM-21): nothing in the engine or the host read
    # them, so an operator who set them changed nothing. Provider retries are
    # bounded by contract C2 (one technical retry per layer,
    # candidate_recovery.CandidateRecoveryProvider) and by
    # PLAN_V2_RATE_LIMIT_RETRY_ATTEMPTS / _BUDGET_SECONDS for a 429.

    # --- Claude Extended Thinking ---
    # A HOST SETTING, NOT AN ENGINE ONE (ledger LM-12 / L-11). It read "LLM
    # temperature for plan generation. 0=deterministic", and plan generation
    # never read it: the engine's Responses requests carry no sampling
    # parameter (the API has no `seed`; tests/unit/test_one_case_one_request_in_
    # every_process.py pins the wire). Only the host's non-engine LLM router
    # (app/services/llm_router.py, not carried by v2) reads it, so it stays.
    LLM_TEMPERATURE: float = Field(
        default=0.0,
        description=(
            "Sampling temperature for the host's non-engine LLM router only "
            "(app/services/llm_router.py). Rehabilitation plan generation does not "
            "read it and sends no sampling parameter. Override via env LLM_TEMPERATURE."
        ),
    )
    CLAUDE_EXTENDED_THINKING_ENABLED: bool = Field(
        default=False, description="Enable extended thinking for complex cases"
    )
    CLAUDE_EXTENDED_THINKING_BUDGET_TOKENS: int = Field(
        default=0, description="Thinking budget tokens (min 1024, must be < max_tokens)"
    )

    # --- Claude Tool Use ---
    CLAUDE_TOOL_USE_ENABLED: bool = Field(
        default=True,
        description="Enable Claude Tool Use for registry queries and PubMed evidence search during plan generation. CRIT-01: must be True for evidence-based prescriptions.",
    )
    CLAUDE_MAX_TOOL_ROUNDS: int = Field(
        default=5,
        description="Maximum tool call rounds per plan generation. 5 rounds covers standard cases.",
    )
    CLAUDE_TOOL_ROUND_TIMEOUT: int = Field(
        default=180,
        description="Per-round API call timeout in seconds. 180s covers Opus emitting up to ~24k output tokens at 30-50 tok/s. With v61-loaded 3-round cap, total ~= 540s upper bound.",
    )
    CLAUDE_TOOL_CUMULATIVE_TIMEOUT: int = Field(
        default=540,
        description="Maximum total time for tool-use session in seconds. 540s + 60s PreFlight + ~30s pre/post = 630s total, fits inside the 720s outer SSE pipeline cap. Hard ceiling 540s in validator.",
    )
    CLAUDE_MIN_PLAN_OUTPUT_CHARS: int = Field(
        default=500,
        description="Minimum character count to consider Claude output as a valid plan. Below this, triggers text-only fallback.",
    )
    CLAUDE_PREFLIGHT_MODEL: str = Field(
        default="claude-haiku-4-5-20251001",
        description=(
            "Model for PreFlight case classification (Stage A diagnosis/medication "
            "extraction). Defaults to Haiku 4.5 - JSON extraction does not need Opus "
            "reasoning. Saves ~15-30s vs falling back to CLAUDE_MODEL=Opus. "
            "Set to empty string to force CLAUDE_MODEL fallback."
        ),
    )

    # --- Claude Vision ---
    CLAUDE_VISION_ENABLED: bool = Field(
        default=False, description="Enable Claude Vision for medical image analysis"
    )

    # --- Manual API key credit balances (update after topping up - no public API to query these) ---
    ANTHROPIC_CREDIT_BALANCE_USD: float | None = Field(
        default=None, description="Manually set Anthropic credit balance in USD"
    )
    OPENAI_CREDIT_BALANCE_USD: float | None = Field(
        default=None, description="Manually set OpenAI credit balance in USD"
    )
    GEMINI_CREDIT_BALANCE_USD: float | None = Field(
        default=None, description="Manually set Gemini credit balance in USD"
    )

    # --- Fortress Safety Gating (A-03: single source of truth) ---
    FORTRESS_SCORE_THRESHOLD: int = Field(
        default=70, description="Plans scoring below this trigger mandatory doctor review."
    )

    # --- SMS non-secret config ---
    ESKIZ_SENDER_ID: str = Field(
        default="4546", description="Eskiz SMS sender ID (from Eskiz dashboard)"
    )
    ESKIZ_BASE_URL: str = Field(
        default="",
        description="Override Eskiz API base URL; defaults to https://notify.eskiz.uz/api when empty",
    )
    ESKIZ_CALLBACK_URL: str = Field(default="", description="Delivery report webhook URL for Eskiz")

    # --- SMS provider selection ---
    SMS_PROVIDER: str = Field(
        default="textup",
        description="Active SMS provider: 'textup' (default) or 'eskiz' (dormant fallback). Flip to roll back with no code change.",
    )
    # --- TextUp non-secret config ---
    TEXTUP_AUTH_BASE_URL: str = Field(
        default="https://api-auth.textup.uz",
        description="TextUp auth host base URL (login endpoint).",
    )
    TEXTUP_SMS_BASE_URL: str = Field(
        default="https://sms-api.textup.uz",
        description="TextUp SMS host base URL (send endpoint).",
    )
    TEXTUP_USER_ID: str = Field(
        default="",
        description="Optional TextUp owner userId override; empty = use user.id from the login response.",
    )
    TEXTUP_NICKNAME_ID: str = Field(
        default="",
        description="Optional TextUp sender alpha-name UUID (nicknameId); empty = send from short number.",
    )
    TEXTUP_TEMPLATE_ID: str = Field(
        default="",
        description=(
            "Optional TextUp approved-template UUID (templateId). On a moderated "
            "account /v1/send requires it, and the message must match the template's "
            "pattern. Empty = omit (raw-message send, rejected by moderated accounts). "
            "This is the OTP template only; see TEXTUP_TEMPLATE_IDS for the rest."
        ),
    )
    TEXTUP_TEMPLATE_IDS: str = Field(
        default="",
        description=(
            "JSON object mapping SMS_TEMPLATES names to their approved TextUp "
            'templateId, e.g. {"account_setup_link": "<uuid>"}. A moderated account '
            "requires an approved templateId on EVERY send: omitting it fails with "
            "'template validation failed(2) ... failed to check template', and "
            "attaching the WRONG one fails with 'failed(1) ... does not match "
            "template pattern'. One id per message type is the only correct shape. "
            "Names absent from this map fall back to TEXTUP_TEMPLATE_ID when the "
            "message text matches the approved OTP copy, else no id is sent."
        ),
    )

    SMS_ENABLED: bool = Field(
        default=False,
        description="Master toggle for actually sending SMS. False = dev mode (log only).",
    )
    # SAFE DEFAULTS (decision HX L-25/L-26). There were none, so a deploy that
    # did not set all three answered every Generate 503
    # GENERATION_CAPACITY_NOT_CONFIGURED. The defaults are the limits staging's
    # database authority runs (12 fleet-wide / 6 per clinic, recovery ledger
    # 2026-09-30), so on PostgreSQL they also match the authority row and are
    # never a configuration_mismatch there. An operator setting overrides them.
    PLAN_GENERATION_ADMISSION_GLOBAL_LIMIT: int | None = Field(
        default=12, gt=0, description="Measured finite fleet-wide queued/running capacity; None refuses new work."
    )
    PLAN_GENERATION_ADMISSION_CLINIC_LIMIT: int | None = Field(
        default=6, gt=0, description="Measured finite per-clinic queued/running capacity; no clinical eligibility rule."
    )
    PLAN_GENERATION_ADMISSION_RETRY_AFTER_SECONDS: int | None = Field(
        default=30, gt=0, description="Configured overload retry pacing; not a generation completion ETA."
    )
    # A CLINIC'S DAILY GENERATION SPEND IS BOUNDED (RC-5). There was no
    # per-clinic (or per-doctor) daily cap: DAILY_COST_BUDGET_USD only feeds a
    # host warning job, so a loop or a burst could spend without limit. Measured
    # spend is ~$0.40 per generation (forensic: 48 jobs, $18.66-20.83), so $50
    # is ~120 generations per clinic per day. New generations and manual
    # retries are refused past it; joins, replays and reused plans cost nothing
    # and are unaffected. None refuses nothing (an explicit operator choice).
    PLAN_GENERATION_CLINIC_DAILY_BUDGET_USD: float | None = Field(
        default=50.0,
        gt=0,
        description=(
            "Recorded provider spend (USD) one clinic's generations may reach in any "
            "rolling 24 hours before new generations and retries are refused."
        ),
    )
    PLAN_GENERATION_MAX_INFLIGHT: int = Field(
        default=6,
        ge=1,
        description=(
            "Maximum rehabilitation generations one process runs at once. The "
            "dispatcher previously created an asyncio task for every queued row "
            "it saw -- up to 20 per ~1s poll -- with no bound at all, so a burst "
            "arrived as unbounded concurrency. Nothing downstream absorbs that: "
            "the DB pool, the provider rate limits and the CPU are all finite, so "
            "the overload surfaced as correlated failure of every in-flight "
            "clinical generation at once, including ones that had nearly "
            "finished. Excess work stays QUEUED in Postgres, which is the ledger, "
            "and is picked up as capacity frees."
        ),
    )
    SMS_ASYNC_ENABLED: bool = Field(default=True)
    SMS_MAX_ATTEMPTS: int = Field(default=5)
    SMS_RETRY_BASE_SECONDS: int = Field(default=30)
    SMS_WORKER_POLL_INTERVAL: int = Field(default=1)
    SMS_WORKER_HEARTBEAT_SECONDS: int = Field(
        default=60,
        description=(
            "How often the SMS worker logs an 'alive' heartbeat. A wedged worker is "
            "otherwise indistinguishable from an idle one, since it only logs on activity."
        ),
    )
    SMS_WORKER_WATCHDOG_SECONDS: int = Field(
        default=300,
        description=(
            "If the SMS worker's poll loop stops making progress for this long, the "
            "watchdog thread aborts the process so start.sh respawns it. 0 disables. "
            "Guards against a silent wedge (e.g. a poll blocked with no timeout), "
            "which strands queued OTPs with no error in the logs."
        ),
    )
    SMS_STUCK_JOB_ALERT_MINUTES: int = Field(
        default=10,
        description=(
            "/health reports degraded when a queued SMS job has been due for longer "
            "than this, which is the symptom of a worker that is not draining the queue."
        ),
    )

    # Production is deployed on uzcure.com - defaults updated to match.
    APP_DOMAIN: str = Field(default="uzcure.com")
    APP_BASE_URL: str = Field(default="https://uzcure.com")
    # EMPTY MEANS "NO VIDEO HOST CONFIGURED", and that is the correct default today.
    # The registry entries are PLACEHOLDERS (video_registry.py says so in its own
    # docstring): the files do not exist, and the previous default pointed at
    # https://videos.myrehab.uz, a host with no DNS record at all. With a non-empty
    # default the app asserted has_video=true for ~723 exercises and seeded dead URLs
    # into exercise_library — a clinical product telling a doctor a demonstration
    # video exists when nothing can be played.
    #
    # Nothing is deleted: the registries keep the exercise_id -> path mapping, which
    # is the manifest of what to record and where each file belongs. When the video
    # server exists, upload against those paths and set this to its base URL — every
    # mapping lights up at once, no code change. See videos_available() in
    # app/services/video_registry.py for the single gate all consumers go through.
    VIDEO_BASE_URL: str = Field(
        default="",
        description=(
            "Base URL of the video host, e.g. https://videos.example.com. EMPTY = no "
            "host configured: video URLs are withheld and has_video reports false, "
            "instead of serving placeholder links that do not resolve."
        ),
    )
    VIDEO_URL_QUERY: str = Field(
        default="",
        description=(
            "Query string appended to every stored video_url at serialization time, "
            "without the leading '?'. Exists for private blob containers reached by "
            "SAS: the container stays private and the token is NOT written into the "
            "database, so rotating an expiring SAS is a one-line app-setting change "
            "instead of rewriting 1,014 rows. Leave empty for a public host."
        ),
    )
    # --- Notifications (secrets declared here for single source of truth) ---
    DAILY_COST_BUDGET_USD: float = Field(
        default=50.0,
        description="Daily LLM cost budget threshold (USD). Warning logged when 24h cost >= this value.",
    )
    FCM_SERVER_KEY: str = Field(
        default="",
        description="Deprecated legacy FCM server key (legacy HTTP API). Prefer FCM HTTP v1 via GOOGLE_APPLICATION_CREDENTIALS.",
    )
    FCM_PROJECT_ID: str = Field(default="", description="Firebase project ID for FCM HTTP v1 API.")
    GOOGLE_APPLICATION_CREDENTIALS: str = Field(
        default="",
        description="Filesystem path to GCP service-account JSON for FCM HTTP v1 / other Google APIs.",
    )
    # The service-account JSON itself, rather than a path to it. PREFERRED in
    # App Service: the container filesystem is ephemeral
    # (WEBSITES_ENABLE_APP_SERVICE_STORAGE=false) and both the full and mobile
    # services run the SAME image, so honouring only a path would mean
    # materialising a private key to disk from two different start scripts.
    # Delivered as a Key Vault reference; takes precedence over the path.
    FCM_CREDENTIALS_JSON: str = Field(
        default="",
        description="GCP service-account JSON (inline) for FCM HTTP v1. Takes precedence over GOOGLE_APPLICATION_CREDENTIALS.",
    )
    # --- APNS (iOS push, v1096) ---
    # All four must be set for iOS delivery to be attempted. When any is
    # missing, _send_apns fails FAST and LOUD (delivery_state='failed',
    # reason 'apns_not_configured') rather than returning a silent False —
    # the audit's §9 finding was that unconfigured iOS push was
    # indistinguishable from successful delivery.
    APNS_AUTH_KEY_PATH: str = Field(
        default="",
        description="Filesystem path to the Apple .p8 auth key (ES256) used to sign APNS JWTs.",
    )
    APNS_KEY_ID: str = Field(
        default="", description="Apple push auth key ID (the 10-char 'kid' JWT header claim)."
    )
    APNS_TEAM_ID: str = Field(
        default="", description="Apple developer team ID (the 'iss' JWT payload claim)."
    )
    APNS_BUNDLE_ID: str = Field(
        default="", description="iOS app bundle identifier, sent as the apns-topic header."
    )
    APNS_USE_SANDBOX: bool = Field(
        default=False,
        description="Route APNS to api.sandbox.push.apple.com instead of production.",
    )

    # --- Mobile client ---
    MOBILE_MIN_APP_VERSION: str = Field(
        default="",
        description=(
            "Oldest mobile app version the API still supports, e.g. '2026.08.1'. "
            "Empty (the default) never asks any client to upgrade; /api/patient/"
            "about-safety also fails open when either version is unparseable."
        ),
    )

    # --- CORS ---
    CORS_ORIGINS: str = Field(
        default="http://localhost:3000,http://localhost:8080,http://localhost:5173,http://127.0.0.1:3000",
        description="Comma-separated list of allowed CORS origins. MUST be set explicitly in production.",
    )
    # The default named the retired myrehab.uz domain and did NOT name uzcure.com,
    # which is the production domain (APP_DOMAIN above). That directly contradicts
    # tests/unit/test_cors_origins.py:71, which asserts myrehab.uz must never be a
    # trusted credentialed origin.
    #
    # It granted nothing today: main.py:750 reads the CORS_ALLOW_ORIGIN_REGEX
    # environment variable directly rather than this field, and the built-in
    # DEFAULT_CORS_ORIGIN_REGEX in app/core/cors.py is what actually applies.
    # Verified against the live API -- a preflight from https://myrehab.uz and
    # from https://anything.myrehab.uz is rejected with 400, while
    # https://uzcure.com and https://www.uzcure.com are allowed. So this was a
    # latent contradiction, not a live exposure. It is corrected so that a future
    # change which does read this field cannot resurrect a retired domain.
    CORS_ALLOW_ORIGIN_REGEX: str = Field(
        # Loopback is not part of this default: app/core/cors.py::cors_policy grants
        # loopback origins only in development/test, whatever this field says.
        default=r"^https://([a-z0-9-]+\.)?uzcure\.com$",
        description="Regex matched against Origin header in addition to CORS_ORIGINS.",
    )

    # --- Rate limiting ---
    RATE_LIMIT_ENABLED: str = Field(
        default="",
        description="Explicit on/off: '1'|'true' to enable, '0'|'false' to disable. Empty = auto (on in production, off in dev/test).",
    )
    DISABLE_RATE_LIMIT: str = Field(
        default="0", description="Legacy kill-switch; '1' disables rate limiting entirely."
    )
    RATE_LIMIT_BYPASS_IPS: str = Field(
        default="",
        description="Comma-separated IPs that bypass rate limiting (internal cron, load balancers).",
    )
    USE_REDIS_RATE_LIMIT: bool = Field(
        default=False,
        description="When True, rate-limit middleware uses Redis instead of in-memory counters.",
    )

    # --- CSRF middleware ---
    MYREHAB_CSRF_ENABLED: bool = Field(
        default=True,
        description="Enable double-submit CSRF middleware. Set to false only during migrations.",
    )

    # --- JWT cookie / CSRF (prep for httpOnly refresh-token migration) ---
    COOKIE_DOMAIN: str = Field(
        default="",
        description="Cookie Domain attribute for auth cookies (e.g. '.uzcure.com'). Empty = host-only.",
    )
    COOKIE_SECURE: bool = Field(
        default=True,
        description="Set Secure flag on auth cookies. Must be True in production HTTPS environments.",
    )
    COOKIE_SAMESITE: str = Field(
        default="lax",
        description="SameSite policy: 'lax' | 'strict' | 'none'. Use 'lax' to survive top-level navigations.",
    )
    COOKIE_NAME_ACCESS: str = Field(
        default="mr_at",
        description="Cookie name for the short-lived access token (when cookie auth is enabled).",
    )
    COOKIE_NAME_REFRESH: str = Field(
        default="mr_rt", description="Cookie name for the long-lived refresh token (httpOnly)."
    )
    CSRF_SECRET: str = Field(
        default="",
        description="Secret for signing CSRF tokens (distinct from SECRET_KEY). Required when cookie auth is enabled - otherwise optional.",
    )
    CSRF_COOKIE_NAME: str = Field(
        default="mr_csrf",
        description="Cookie name for the double-submit CSRF token (readable from JS).",
    )
    CSRF_HEADER_NAME: str = Field(
        default="X-CSRF-Token",
        description="Request header that clients must echo with the CSRF cookie value.",
    )

    # --- Redis ---
    REDIS_URL: str = Field(
        default="redis://redis:6379/0",
        description="Redis connection URL. Include password in-URL or via REDIS_PASSWORD.",
    )
    REDIS_PASSWORD: str = Field(
        default="",
        description="Redis password for authentication (production security). Merged into REDIS_URL by build_redis_url().",
    )

    # --- Malware scanning (P1-005; app/core/malware_scan.py) ---
    # These fields MUST exist on Settings: the scanner reads them via
    # getattr/settings.* and model_config has extra="ignore", so without
    # real fields an env var is silently dropped and scanning is a no-op.
    MALWARE_HASH_BLACKLIST_PATH: str = Field(
        default="app/seeds/malware_hash_blacklist_example.txt",
        description="SHA-256 hash blacklist path (one hex hash per line). Empty/missing -> empty blacklist.",
    )
    CLAMD_ENABLED: bool = Field(
        default=False,
        description="Enable ClamAV daemon scan. Requires reachable clamd. When false, only hash blacklist runs.",
    )
    CLAMD_HOST: str = Field(
        default="clamav",
        description="clamd daemon hostname (used only when CLAMD_ENABLED=true).",
    )
    CLAMD_PORT: int = Field(
        default=3310,
        description="clamd daemon TCP port (default 3310).",
    )
    CLAMD_TIMEOUT_SECONDS: float = Field(
        default=30.0,
        description="Socket timeout (seconds) for clamd scan calls.",
    )
    EVIDENCE_CACHE_MAX_AGE_DAYS: int = Field(
        default=30,
        # At least one day. 0 was documented as "disables the staleness gate"
        # (serve forever) while `_cache_row_is_fresh` treats it as "nothing is
        # fresh", which silently turned off both evidence caches (DPB-7). The
        # code's fail-closed reading is kept and the ambiguous value refused.
        ge=1,
        description=(
            "Max age (days, >= 1) a cached evidence row is served before it is "
            "treated as stale (a miss that forces a live refresh). The weekly "
            "ingest job refreshes rows; this bounds how long a stalled ingest can "
            "serve frozen evidence. There is no value that disables the gate."
        ),
    )
    ALLOW_UNSCANNED_UPLOADS: bool | None = Field(
        default=None,
        description=(
            "Posture when NO real malware scanner is configured (ClamAV off AND "
            "empty hash blacklist). None (default) = fail closed in production "
            "(reject unscannable uploads) and permissive elsewhere. Set true to "
            "explicitly accept unscanned uploads in production (logged loudly), "
            "false to force fail-closed everywhere."
        ),
    )

    # --- OTP debug echoing (MUST be False in production) ---
    OTP_ECHO_ENABLED: bool = Field(
        default=False,
        description="When True and ENVIRONMENT != production, OTP code returned in response body (dev convenience). Never enable in prod.",
    )
    # --- OTP universal dev code (MUST be False anywhere real users sign in) ---
    # The '000000' bypass used to be live on every non-production host: staging
    # runs ENVIRONMENT=development, so anyone who knew a phone number could sign
    # in there. The bypass now needs BOTH a development/test ENVIRONMENT and
    # this explicit opt-in, following the OTP_ECHO_ENABLED pattern above.
    OTP_DEV_BYPASS_ENABLED: bool = Field(
        default=False,
        description=(
            "When True and ENVIRONMENT is development/test/testing, the universal OTP "
            "'000000' is accepted (local testing without SMS). Never enable in prod or staging."
        ),
    )

    # --- Background scheduler ---
    SCHEDULER_ENABLED: bool = Field(
        default=True,
        description="Master toggle for APScheduler. Set to false to disable all background jobs.",
    )

    # --- Audit log directory ---
    AUDIT_LOG_DIR: str = Field(
        default="./logs/audit", description="Directory where immutable audit logs are written."
    )

    # --- Runtime-writable storage root ---
    # WHERE the app writes is CONFIGURATION, never module location. Deriving a
    # writable directory from `__file__` put runtime state inside the source
    # package: `app/api/endpoints/mdt.py` resolved three parents up to
    # `/app/app/uploads`, which is inside the read-only source mount used by
    # every hardened deployment, so the worker died at import with
    # `OSError: [Errno 30] Read-only file system` (reproduced 2026-08-30 in the
    # production-equivalent analogue). The Dockerfile's own contract says every
    # runtime write lives under /app - i.e. `/app/uploads`, the PARENT of the
    # `app` package - and the default below is exactly that, resolved from the
    # package location once here rather than re-derived at each call site.
    UPLOAD_ROOT: str = Field(
        default="",
        description=(
            "Root directory for runtime-writable uploads. Defaults to the "
            "parent of the installed 'app' package (/app/uploads in the "
            "container image). Set it to a mounted volume in any deployment "
            "whose source tree is read-only."
        ),
    )

    CHAT_ATTACHMENTS_ENABLED: bool = Field(
        default=False,
        description="Patient↔doctor chat attachments. Enable only where UPLOAD_ROOT is one "
        "volume shared by every API process that serves /api/messages.",
    )

    # --- Plan Limits ---
    MAX_PLANS_PER_PATIENT: int = Field(
        default=2,
        description="Maximum number of active rehab plans a single patient can have.",
    )

    # --- Medication dose-slot timing ---
    MED_REMINDER_LEAD_MIN: int = Field(
        default=15,
        description="Minutes before a dose slot to send the first ('soon') reminder.",
    )
    MED_DOSE_GRACE_MIN: int = Field(
        default=15,
        description="Minutes after a dose slot the intake window stays open; past it the "
        "dose is 'missed'. Intake window = [slot, slot + grace].",
    )

    # --- Support Contact ---
    SUPPORT_ADMIN_PHONE: str = Field(
        default="", description="Admin phone for support fallback (e.g., +998901234567)"
    )
    SUPPORT_ADMIN_EMAIL: str = Field(default="", description="Admin email for support fallback")

    # --- Zoom Video SDK Config ---
    ZOOM_VIDEO_SDK_KEY: str = Field(default="", description="Zoom Video SDK Key")
    ZOOM_VIDEO_SDK_SECRET: str = Field(default="", description="Zoom Video SDK Secret")
    ZOOM_VIDEO_SDK_TOKEN_TTL_SECONDS: int = Field(
        default=7200,
        ge=1800,
        le=172800,
        description="Zoom Video SDK token lifetime in seconds (30 min to 48 hours).",
    )

    model_config = SettingsConfigDict(
        # Resolved once at module scope -- see the ENV_FILE note at the top.
        # Must not be a second hardcoded ".env": that is the channel pydantic
        # reads directly, independent of load_dotenv().
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    @field_validator("CLAUDE_MODEL")
    @classmethod
    def _warn_if_not_opus(cls, v: str) -> str:
        # Medical-accuracy advisory: platform target is >=90% clinical accuracy, which
        # in production has consistently required Opus-class models. If the env sets
        # a lighter model (Sonnet/Haiku), log a warning so ops can course-correct.
        if v and "opus" not in v.lower():
            import logging

            logging.warning(
                f"[CONFIG] CLAUDE_MODEL='{v}' is not an Opus variant. Platform target "
                f"is >=90% medical accuracy - Opus is strongly recommended. "
                f"Set CLAUDE_MODEL=claude-opus-4-7 in .env for accuracy-first mode."
            )
        return v

    @field_validator("CLAUDE_MAX_TOOL_ROUNDS")
    @classmethod
    def _clamp_max_tool_rounds(cls, v: int) -> int:
        if v > 16:
            import logging

            logging.warning(
                f"[CONFIG] CLAUDE_MAX_TOOL_ROUNDS={v} exceeds ceiling of 16. Clamping to 16."
            )
            return 16
        if v < 1:
            return 1
        return v

    @field_validator("CLAUDE_TOOL_CUMULATIVE_TIMEOUT")
    @classmethod
    def _clamp_tool_cumulative_timeout(cls, v: int) -> int:
        if v > 540:
            raise ValueError(
                f"CLAUDE_TOOL_CUMULATIVE_TIMEOUT={v}s exceeds hard ceiling of 540s "
                f"(upstream pipeline budget 570s minus 30s post-gen reserve). "
                f"Set to 540 or lower."
            )
        if v < 60:
            raise ValueError(f"CLAUDE_TOOL_CUMULATIVE_TIMEOUT={v}s is below minimum of 60s.")
        return v

    @field_validator("CLAUDE_TOOL_ROUND_TIMEOUT")
    @classmethod
    def _clamp_tool_round_timeout(cls, v: int) -> int:
        if v > 300:
            raise ValueError(
                f"CLAUDE_TOOL_ROUND_TIMEOUT={v}s exceeds hard ceiling of 300s. Set to 300 or lower."
            )
        if v < 60:
            raise ValueError(f"CLAUDE_TOOL_ROUND_TIMEOUT={v}s is below minimum of 60s.")
        return v

    @field_validator("SECRET_KEY")
    @classmethod
    def validate_secret_key(cls, v: str) -> str:
        """SECRET_KEY is required - no default, no dev fallback.
        Boss directive: secrets must come from .env only."""
        if not v:
            raise ValueError("SECRET_KEY must be set in .env. Generate with: openssl rand -hex 32")
        if v == "dev-secret-key-change-in-production":
            raise ValueError(
                "SECRET_KEY is still set to the dev placeholder. "
                "Generate a real one with: openssl rand -hex 32"
            )
        if len(v) < 32:
            raise ValueError("SECRET_KEY must be at least 32 characters")
        return v

    @field_validator("ENCRYPTION_KEY_V1")
    @classmethod
    def validate_encryption_key(cls, v: str, info) -> str:
        """HIPAA-01: ENCRYPTION_KEY_V1 is required for PHI encryption.
        Boss directive: no defaults - must come from .env."""
        normalized = (v or "").strip().lower()
        placeholder_values = {
            "change-me-encryption-key",
            "change-me",
            "replace-me",
            "replace-me-encryption-key",
            "replace-with-fernet-key-44-chars",
        }

        if not v:
            raise ValueError(
                "ENCRYPTION_KEY_V1 is required in .env for HIPAA-compliant PHI encryption. "
                "Generate with: python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'"
            )

        if normalized in placeholder_values:
            raise ValueError(
                "ENCRYPTION_KEY_V1 is still set to a placeholder value. "
                "Generate a real Fernet key with: "
                "python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'"
            )

        # Validate it's a valid Fernet key
        try:
            from cryptography.fernet import Fernet

            Fernet(v.encode() if isinstance(v, str) else v)
        except Exception as e:
            raise ValueError(f"Invalid ENCRYPTION_KEY_V1 (must be 32-byte url-safe base64): {e}")

        return v

    @field_validator("ENCRYPTION_KEY_V2")
    @classmethod
    def validate_encryption_key_v2(cls, v: str) -> str:
        """Validate optional V2 key is a valid Fernet key when provided."""
        if not v:
            return v  # Optional - empty means single-key mode

        try:
            from cryptography.fernet import Fernet

            Fernet(v.encode() if isinstance(v, str) else v)
        except Exception as e:
            raise ValueError(f"Invalid ENCRYPTION_KEY_V2: {e}")

        return v

    @field_validator("BLIND_INDEX_KEY_V1")
    @classmethod
    def validate_blind_index_key(cls, v: str) -> str:
        """Require a generated 256-bit key; phrases and placeholders are rejected."""
        import base64

        if not v:
            raise ValueError(
                "BLIND_INDEX_KEY_V1 is required for PHI blind indexes. Generate a 256-bit key."
            )
        try:
            decoded = base64.b64decode(v.encode("ascii"), altchars=b"-_", validate=True)
        except (ValueError, UnicodeError) as exc:
            raise ValueError("BLIND_INDEX_KEY_V1 must be a url-safe base64 key") from exc
        if len(decoded) != 32:
            raise ValueError("BLIND_INDEX_KEY_V1 must decode to exactly 32 bytes")
        return v

    @field_validator("MYREHAB_SIGNING_KEY_V1")
    @classmethod
    def validate_signing_key(cls, v: str) -> str:
        """Evidence ledger HMAC signing key - required, no dev fallback."""
        if not v:
            raise ValueError(
                "MYREHAB_SIGNING_KEY_V1 is required in .env for evidence ledger integrity. "
                "Generate with: openssl rand -hex 32"
            )
        if v == "dev-signing-key-change-in-production":
            raise ValueError(
                "MYREHAB_SIGNING_KEY_V1 is still set to the dev placeholder. "
                "Generate a real one with: openssl rand -hex 32"
            )
        if len(v) < 32:
            raise ValueError("MYREHAB_SIGNING_KEY_V1 must be at least 32 characters")
        return v

    @field_validator("CRON_SECRET")
    @classmethod
    def validate_cron_secret(cls, v: str) -> str:
        """Cron endpoint secret - required."""
        if not v:
            raise ValueError(
                "CRON_SECRET is required in .env to protect internal cron endpoints. "
                "Generate with: openssl rand -hex 32"
            )
        if len(v) < 16:
            raise ValueError("CRON_SECRET must be at least 16 characters")
        return v

    @field_validator("LLM_FIXTURE_MODE")
    @classmethod
    def validate_fixture_mode(cls, v: bool, info: ValidationInfo) -> bool:
        """Fixture generation is a development affordance and nothing else.

        With it on, every plan is answered locally — from a recording where one
        exists and from the stage's own schema where none does. That is exactly
        what a local environment needs and exactly what must never happen to a
        patient, so the flag is refused rather than ignored outside development.
        Refusing at construction means the process does not start, instead of
        starting and quietly serving synthesised clinical content.
        """
        # DEPLOYMENT_CLASS is validated before this field. Use that resolved
        # value, including constructor/env-file precedence, not a second read.
        if v and _real_deployment(info.data.get("DEPLOYMENT_CLASS") or ""):
            raise ValueError(
                "LLM_FIXTURE_MODE is only valid when DEPLOYMENT_CLASS is local or "
                "test. It answers generations from local fixtures, so enabling it "
                "anywhere else would serve synthesised content as a clinical plan."
            )
        return v

    # NO ANTHROPIC_API_KEY VALIDATOR (LM-23). It refused to start the
    # application without an Anthropic key, and with a placeholder one, for a
    # vendor the engine no longer routes: the provider wave removed every
    # Anthropic/Gemini adapter and the engine reaches OpenAI only, whose key may
    # also come from the provider-config row (llm_factory). Engine boot checks
    # only what the engine routes; a host feature that calls Anthropic refuses
    # at its own use.

    @field_validator("DATABASE_URL")
    @classmethod
    def validate_database_url(cls, v: str, info: ValidationInfo) -> str:
        """D-02: DATABASE_URL is always required - no SQLite fallback"""
        if not v:
            raise ValueError(
                "DATABASE_URL must be set in .env. "
                "Example: postgresql://user:pass@localhost:5432/myrehab"
            )
        if "sqlite" in v.lower():
            if _real_deployment(info.data.get("DEPLOYMENT_CLASS") or ""):
                raise ValueError(
                    "SQLite is not allowed in production. "
                    "Set DATABASE_URL to a PostgreSQL connection string."
                )
        # Block obvious placeholder passwords in the URL
        _bad_passwords = ("pass", "password", "changeme", "yourpassword", "postgres")
        try:
            from urllib.parse import urlparse

            _parsed = urlparse(v)
            if _parsed.password and _parsed.password.lower() in _bad_passwords:
                raise ValueError(
                    f"DATABASE_URL contains a placeholder password ({_parsed.password!r}). "
                    "Set the real database password."
                )
        except ValueError:
            raise
        except Exception:
            pass
        return v

    @field_validator("DB_SSLMODE")
    @classmethod
    def validate_db_sslmode(cls, v: str, info: ValidationInfo) -> str:
        """Reject weak SSL modes in production. MITM-resistant modes only."""
        normalized = (v or "").strip().lower()
        strong_modes = {"require", "verify-ca", "verify-full"}
        if _real_deployment(info.data.get("DEPLOYMENT_CLASS") or "") and normalized not in strong_modes:
            raise ValueError(
                f"DB_SSLMODE={v!r} is not safe for production. "
                f"Use one of {sorted(strong_modes)}. Set DB_SSLMODE in the prod .env."
            )
        return v

    @field_validator("OPENAI_API_KEY")
    @classmethod
    def validate_openai_key(cls, v: str, info: ValidationInfo) -> str:
        """OpenAI API key - optional (Claude fallback). Validate if set."""
        if not v or (info.data.get("DEPLOYMENT_CLASS") or "") == "test":
            return v
        _placeholders = (
            "sk-proj-placeholder",
            "sk-placeholder",
            "your-openai-key",
            "placeholder",
            "changeme",
        )
        if any(v == p or v.startswith(p) for p in _placeholders):
            raise ValueError(
                "OPENAI_API_KEY appears to be a placeholder. "
                "Set a real key or leave empty to disable OpenAI fallback."
            )
        return v

    @field_validator("ARTIFACT_SIGNING_KEY")
    @classmethod
    def validate_artifact_signing_key(cls, v: SecretStr | None) -> SecretStr | None:
        if v is None or not v.get_secret_value():
            return None
        if len(v.get_secret_value().encode("utf-8")) < 32:
            raise ValueError("ARTIFACT_SIGNING_KEY must be at least 32 bytes")
        return v

    @model_validator(mode="after")
    def _refuse_development_label_when_deployed(self) -> "Settings":
        """A deployed process must not run under a development/test label.

        Deployed means DEPLOYED=true (set by the deploy, never locally) or a
        declared real DEPLOYMENT_CLASS (staging/production). Either one with
        ENVIRONMENT outside staging/production refuses to start, instead of
        silently enabling every development-only affordance keyed on the label.
        """
        declared_real = _real_deployment(self.DEPLOYMENT_CLASS or "") is True
        if (self.DEPLOYED or declared_real) and self.ENVIRONMENT not in ("staging", "production"):
            signal = "DEPLOYED=true" if self.DEPLOYED else f"DEPLOYMENT_CLASS={self.DEPLOYMENT_CLASS!r}"
            raise ValueError(
                f"ENVIRONMENT={self.ENVIRONMENT!r} is a development/test label but this process "
                f"is a deployed service ({signal}). Set ENVIRONMENT=staging or ENVIRONMENT=production "
                "in the deployment's app.env; a deployed service never runs with a development label."
            )
        return self

    @model_validator(mode="after")
    def _require_artifact_signing_key(self) -> "Settings":
        """Refuse to boot a staging/production deployment without
        ARTIFACT_SIGNING_KEY (audit R8): every plan approval there would
        otherwise either fail or be bound by a hash anyone can recompute."""
        if self.is_production and self.ARTIFACT_SIGNING_KEY is None:
            raise ValueError(
                "ARTIFACT_SIGNING_KEY is required when DEPLOYMENT_CLASS is staging or production. "
                "Generate with: openssl rand -hex 32"
            )
        return self

    @model_validator(mode="after")
    def _refuse_unresolved_keyvault_references(self) -> "Settings":
        """Refuse to boot with an unresolved ``@Microsoft.KeyVault(...)`` literal
        in any secret-typed setting (audit G, D8). App Service substitutes the
        literal reference string when resolution fails; until now the process
        would sign JWTs with it, gate cron routes on it and call providers with
        it. Names only in the message, never values."""
        from app.core.config_contract import unresolved_keyvault_references

        bad = unresolved_keyvault_references(
            {n: getattr(self, n, None) for n in type(self).model_fields}
        )
        if bad:
            raise ValueError(
                "Unresolved Key Vault reference in secret settings: "
                + ", ".join(bad)
                + ". The app's managed identity cannot read these secrets or the "
                "reference URI is wrong; fix the reference, do not boot with it."
            )
        return self

    @model_validator(mode="after")
    def _enforce_distinct_secret_material(self) -> "Settings":
        """Refuse to start when two distinct secrets share one value (RC-39).

        Every other secret check on this model is a `@field_validator`, which by
        construction sees exactly one field and therefore cannot notice that two
        fields hold the SAME value. Production ran that way until 2026-08-31:
        CSRF_SECRET and MYREHAB_SIGNING_KEY_V1 were byte-identical, so the key
        signing the tamper-evident evidence ledger (ledger_writer.py:130) was
        also the key signing the `mr_csrf` cookie -- a value deliberately
        readable by JavaScript (auth_cookies.py:127 forces httponly=False).
        One disclosure would have covered both trust domains.

        Applies in EVERY environment, not just production: staging resolves the
        same Key Vault, and a collision caught only in production is caught in
        the place it costs most.

        Empty means "not set", so unset optional secrets (CSRF_SECRET and
        MYREHAB_SIGNING_KEY_V2 both default to "") are skipped -- comparing them
        naively would refuse to boot every default deployment, which would be a
        far worse outage than the defect this prevents.
        """
        seen: dict[str, str] = {}
        collisions: list[str] = []

        for name in (
            "SECRET_KEY",
            "CSRF_SECRET",
            "MYREHAB_SIGNING_KEY_V1",
            "MYREHAB_SIGNING_KEY_V2",
            "CRON_SECRET",
            "ENCRYPTION_KEY_V1",
            "BLIND_INDEX_KEY_V1",
            "ARTIFACT_SIGNING_KEY",
        ):
            value = getattr(self, name, "") or ""
            if isinstance(value, SecretStr):
                value = value.get_secret_value()
            if not value:
                continue
            if value in seen:
                collisions.append(f"{seen[value]} and {name}")
            else:
                seen[value] = name

        if collisions:
            # Names only -- never echo the offending secret into a boot log.
            raise ValueError(
                "Distinct secrets must not share a value: "
                + "; ".join(collisions)
                + ". Each one underwrites a different trust domain, so reusing "
                "a value gives the most exposed secret the blast radius of the "
                "most sensitive one. Generate a separate value for each with: "
                "openssl rand -hex 32"
            )

        return self

    @model_validator(mode="after")
    def _enforce_production_safety(self) -> "Settings":
        """Fail-closed production guard (P0-10).

        When ENVIRONMENT=production, refuse to start if any runtime-config value
        is unsafe. Per-field validators already reject weak secrets, SQLite, and
        weak DB SSL modes; this gate covers the remaining CROSS-FIELD production
        invariants that no single-field validator can see, and reports EVERY
        violation in one message so an operator fixes them in a single pass
        instead of one failed boot at a time. Dev/test are unaffected -- the
        guard returns immediately when not in production.

        Note: production-safe values are the field defaults, so a deploy that
        relies on the defaults passes; this only fires when something unsafe was
        explicitly set (e.g. DEBUG=true copied from .env.example).
        """
        if not self.is_production:
            return self

        problems: list[str] = []

        if self.DEBUG:
            problems.append("DEBUG must be false in production (set DEBUG=false).")
        if not self.MYREHAB_CSRF_ENABLED:
            problems.append("MYREHAB_CSRF_ENABLED must be true in production (CSRF protection).")
        if not self.COOKIE_SECURE:
            problems.append(
                "COOKIE_SECURE must be true in production (Secure flag on auth cookies)."
            )
        if self.OTP_ECHO_ENABLED:
            problems.append("OTP_ECHO_ENABLED must be false in production (never echo OTP codes).")
        if self.OTP_DEV_BYPASS_ENABLED:
            problems.append(
                "OTP_DEV_BYPASS_ENABLED must be false in production (no universal OTP)."
            )

        if self.WORKSPACE_ACCESS_ENABLED:
            workspace_fields = (
                "WORKSPACE_ACCESS_DOCTOR_PHONE",
                "WORKSPACE_ACCESS_CLINIC_ADMIN_PHONE",
                "WORKSPACE_ACCESS_NURSE_PHONE",
                "WORKSPACE_ACCESS_PATIENT_PHONE",
                "WORKSPACE_ACCESS_CAREGIVER_PHONE",
                # WORKSPACE_ACCESS_SYSTEM_ADMIN_PHONE is NOT required, and the
                # role it fed no longer exists. It mapped to `admin`, which
                # `deps/__init__.py` grants set_bypass_rls(True) -- so requiring
                # it obliged every deployment to configure an account that, if
                # ever reachable, reads across every clinic.
            )
            missing_workspace_fields = [
                name for name in workspace_fields if not str(getattr(self, name, "")).strip()
            ]
            if missing_workspace_fields:
                problems.append(
                    "WORKSPACE_ACCESS_ENABLED requires all clinical account mappings: "
                    + ", ".join(missing_workspace_fields)
                )
            configured_workspace_phones = [
                str(getattr(self, name, "")).strip()
                for name in workspace_fields
                if str(getattr(self, name, "")).strip()
            ]
            if len(configured_workspace_phones) != len(set(configured_workspace_phones)):
                problems.append("Workspace access account mappings must use distinct phones.")

        # Rate limiting must be effectively ON in production. Empty
        # RATE_LIMIT_ENABLED means auto-on in production, which is fine; an
        # explicit '0'/'false', or DISABLE_RATE_LIMIT truthy, turns it off.
        if _is_truthy(self.DISABLE_RATE_LIMIT):
            problems.append(
                "DISABLE_RATE_LIMIT must not be enabled in production (rate limiting is required)."
            )
        if _is_falsey(self.RATE_LIMIT_ENABLED):
            problems.append(
                "RATE_LIMIT_ENABLED must not be '0'/'false' in production "
                "(leave it empty for auto-on, or set '1'/'true')."
            )

        # CORS must not match all origins in production.
        origins = [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]
        if any(o == "*" for o in origins):
            problems.append("CORS_ORIGINS must not contain '*' in production (list exact origins).")
        if _is_catch_all_origin_regex(self.CORS_ALLOW_ORIGIN_REGEX):
            problems.append("CORS_ALLOW_ORIGIN_REGEX must not match every origin in production.")

        # Access-token lifetime must be bounded.
        if self.ACCESS_TOKEN_EXPIRE_MINUTES < 1:
            problems.append("ACCESS_TOKEN_EXPIRE_MINUTES must be >= 1.")
        elif self.ACCESS_TOKEN_EXPIRE_MINUTES > _MAX_PROD_ACCESS_TOKEN_MINUTES:
            problems.append(
                f"ACCESS_TOKEN_EXPIRE_MINUTES={self.ACCESS_TOKEN_EXPIRE_MINUTES} exceeds the "
                f"production ceiling of {_MAX_PROD_ACCESS_TOKEN_MINUTES} minutes (24h)."
            )

        legacy_cutoff = self.LEGACY_UNTYPED_ACCESS_TOKENS_UNTIL
        if legacy_cutoff is not None:
            if legacy_cutoff.tzinfo is None:
                legacy_cutoff = legacy_cutoff.replace(tzinfo=timezone.utc)
            latest_safe_cutoff = datetime.now(timezone.utc) + timedelta(
                minutes=self.ACCESS_TOKEN_EXPIRE_MINUTES
            )
            if legacy_cutoff > latest_safe_cutoff:
                problems.append(
                    "LEGACY_UNTYPED_ACCESS_TOKENS_UNTIL may not extend beyond one configured "
                    "access-token lifetime."
                )

        if problems:
            raise ValueError(
                "Unsafe configuration for ENVIRONMENT=production. Fix all of the "
                "following before starting:\n  - " + "\n  - ".join(problems)
            )
        return self

    @property
    def is_production(self) -> bool:
        """A real deployment: DEPLOYMENT_CLASS staging/production (one rule, S1/ENV-1)."""
        return _real_deployment(self.DEPLOYMENT_CLASS or "")

    def build_redis_url(self) -> str:
        """
        Build Redis URL with password authentication support.

        Returns:
            Redis URL in format: redis://:password@host:port/db

        Examples:
            No password: redis://redis:6379/0
            With password: redis://:mypassword@redis:6379/0
        """
        if not self.REDIS_PASSWORD:
            return self.REDIS_URL

        # Parse existing URL to extract components
        import re

        match = re.match(r"redis://([^:/@]+):(\d+)/(\d+)", self.REDIS_URL)
        if match:
            host, port, db = match.groups()
            return f"redis://:{self.REDIS_PASSWORD}@{host}:{port}/{db}"

        # If URL format doesn't match, just return original
        # (e.g., already has password or custom format)
        return self.REDIS_URL


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
