"""
LLM error classification
========================

Classifies exceptions from Anthropic SDK calls into three buckets:

- TRANSIENT: network / rate-limit / 5xx / timeout — retry is appropriate,
  circuit breaker should record failure (genuine provider-health signal).
- NON_TRANSIENT: request-side 4xx (bad request, auth, not found) — retrying
  the same payload will get the same rejection; circuit breaker must NOT
  record these because they are caller bugs, not provider outages.
- UNKNOWN: anything we couldn't confidently classify — treated as
  NON_TRANSIENT to avoid retry storms on unexpected error shapes.

Classification uses typed exceptions from the ``anthropic`` SDK
(``BadRequestError``, ``RateLimitError``, etc.) where available, and falls
back to string inspection only if the exception type is not recognized
(e.g. wrapped in a custom exception whose ``__cause__`` was lost).
"""

from __future__ import annotations

import asyncio
import enum
import re
from dataclasses import dataclass

try:
    import anthropic  # type: ignore

    _ANTHROPIC_AVAILABLE = True
except Exception:  # pragma: no cover — SDK not importable in rare test envs
    anthropic = None  # type: ignore
    _ANTHROPIC_AVAILABLE = False

try:
    import openai  # type: ignore

    _OPENAI_AVAILABLE = True
except Exception:
    openai = None  # type: ignore
    _OPENAI_AVAILABLE = False


class ErrorClass(str, enum.Enum):
    TRANSIENT = "transient"
    NON_TRANSIENT = "non_transient"
    UNKNOWN = "unknown"


class ProviderFailureKind(str, enum.Enum):
    """Provider-neutral failure contract used by every fallback leg."""

    TRANSIENT_UNAVAILABLE = "transient_unavailable"
    ACCOUNT_UNAVAILABLE = "account_unavailable"
    CAPABILITY_UNAVAILABLE = "capability_unavailable"
    REQUEST_INVALID = "request_invalid"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ProviderFailureDisposition:
    kind: ProviderFailureKind
    failover: bool
    count_for_breaker: bool
    # HTTP status that drove the classification, when one existed. Lets the
    # worker map kinds onto the v1.1 taxonomy (429 -> PROVIDER_RATE_LIMIT,
    # 5xx -> PROVIDER_5XX) without re-parsing exceptions.
    status: int | None = None


# ---------------------------------------------------------------------------
# HTTP status taxonomy
# ---------------------------------------------------------------------------
# Status codes whose semantics make retry reasonable. Note: 408 (request
# timeout) is included here because the server is telling us it didn't receive
# the request in time — the canonical retry scenario.
_TRANSIENT_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504, 529})

# Status codes that indicate a request-side defect. Retrying the same payload
# against the same endpoint will produce the same rejection, so these must not
# count toward the provider's circuit breaker.
_NON_TRANSIENT_STATUS = frozenset({400, 401, 403, 404, 409, 410, 422})


# Keyword fallback for cases where the exception is wrapped and the typed
# SDK exception is not directly reachable. Kept conservative — only patterns
# that unambiguously indicate transient infrastructure problems.
_TRANSIENT_KEYWORDS = (
    "overloaded",
    "rate limit",
    "too many request",
    "timeout",
    "timed out",
    "connection reset",
    "connection refused",
    "temporarily unavailable",
    "service unavailable",
    "bad gateway",
    "gateway timeout",
    "internal server error",
)


def _status_code_from(exc: BaseException) -> int | None:
    """Best-effort extract of an HTTP status code from an exception."""
    code = getattr(exc, "status_code", None)
    if isinstance(code, int):
        return code
    # anthropic.APIStatusError chains the original response
    resp = getattr(exc, "response", None)
    if resp is not None:
        code = getattr(resp, "status_code", None)
        if isinstance(code, int):
            return code
    return None


def _structured_error_text(exc: BaseException) -> str:
    """Flatten only the provider error envelope, never request/patient content."""

    values: list[str] = []

    def visit(value) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if str(key).lower() in {"error", "type", "code", "message", "detail"}:
                    visit(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                visit(item)
        elif isinstance(value, (str, int)):
            values.append(str(value).lower())

    visit(getattr(exc, "body", None))
    if not values:
        values.append(str(exc).lower())
    return " ".join(values)


# THE ACCOUNT CANNOT PAY. Read from the provider's structured error envelope
# only (type, code, message), never request or patient content, and decided
# BEFORE the transient check: these arrive as HTTP 429 like a busy provider, and
# a 429 used to be TRANSIENT before the account was looked at. Staging and
# production, 2026-10-01, OpenAI:
#   429 "You have no credits remaining. Add credits to continue using the API at
#        https://platform.openai.com/settings/organization/billing/."
# was slept on, retried, and stored as PROVIDER_RATE_LIMIT "may be retried
# later". Gemini's "You exceeded your current quota, please check your plan and
# billing details" and Anthropic's "credit balance is too low" are the same
# condition. This is the one list; rate_limit_retry_provider asks this module.
_ACCOUNT_UNAVAILABLE_MARKERS = (
    "credit balance",
    "insufficient_quota",
    "billing quota",
    "billing hard limit",
    "payment required",
    "account balance",
    "no credits remaining",
    "add credits",
    "settings/organization/billing",
    "exceeded your current quota",
    "check your plan and billing",
)
_CAPABILITY_MARKERS = (
    "unknown model",
    "invalid model",
    "model name",
    "model_not_found",
    "does not exist",
    "not a valid model",
)
_TRANSIENT_CLASS_NAMES = {
    "APIConnectionError",
    "APITimeoutError",
    "InternalServerError",
    "RateLimitError",
    "ServiceUnavailableError",
    "OverloadedError",
    "TimeoutException",
    "ConnectTimeout",
    "ReadTimeout",
    "WriteTimeout",
    "PoolTimeout",
}


def is_infrastructure_failure(exc: BaseException) -> bool:
    """True when an exception is an infrastructure/provider failure, never a
    clinical or contract verdict.

    THE ONE PREDICATE internal stage boundaries must consult before folding an
    exception into a clinical-sounding domain error. Added 2026-08-30 after a
    per-call TimeoutError (SSL read stall) inside claim grounding was folded
    into SafetyVerdictBlocked and surfaced to the doctor as
    CLAIM_EVIDENCE_BLOCKED:preassembly_claim_graph_rejected - an engineering
    failure masquerading as a clinical grounding rejection (job 47da73f1). The
    worker boundary already classifies provider-shaped exceptions (the 2026-08
    fix for the same masquerade class); boundaries that re-type exceptions
    BEFORE the worker sees them must use this same gate, not a hand-rolled one.
    """
    if getattr(exc, "status_code", None) is not None:
        return True
    module = type(exc).__module__ or ""
    if module.startswith(("openai", "anthropic", "google", "httpx", "httpcore", "ssl")):
        return True
    if classify_error(exc) is ErrorClass.TRANSIENT:
        return True
    names = {cls.__name__ for cls in type(exc).__mro__}
    return bool(names.intersection(_TRANSIENT_CLASS_NAMES))


def account_cannot_pay(exc: BaseException, *, structured_only: bool = False) -> bool:
    """True when the provider's own error envelope says the account is out of funds or quota.

    `structured_only` reads the provider's structured body and nothing else: an
    exception whose MESSAGE merely quotes another leg ("Legs: openai: busy ||
    gemini: out of quota") is not itself an account that cannot pay.
    """
    if structured_only and not isinstance(getattr(exc, "body", None), dict):
        return False
    envelope = _structured_error_text(exc)
    return bool(envelope) and any(marker in envelope for marker in _ACCOUNT_UNAVAILABLE_MARKERS)


def text_says_cannot_pay(text: str) -> bool:
    """The same account markers, applied to one leg's own text (a chain's `Legs:` entry)."""
    lowered = str(text or "").lower()
    return any(marker in lowered for marker in _ACCOUNT_UNAVAILABLE_MARKERS)


def provider_error_fields(exc: BaseException) -> str:
    """`type=... code=...` from the provider's error envelope, for logs that must show them."""
    body = getattr(exc, "body", None)
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        error = body if isinstance(body, dict) else {}
    return f"type={error.get('type')!s} code={error.get('code')!s}"


def provider_exception_label(exc: BaseException) -> str:
    """A log label for a provider exception that never quotes its message (A02-F4).

    Provider messages can echo the request (an invalid-value error quotes the value
    it rejected), and the PHI masking filter recognises only patterned identifiers,
    not clinical prose. The label is the exception type, the HTTP status and the
    provider envelope's own type/code: enough to diagnose, nothing of the case.
    """
    return f"{type(exc).__name__} status={_status_code_from(exc)} {provider_error_fields(exc)}"


def classify_provider_failure(
    exc: BaseException, *, forced_contract_violation: bool = False
) -> ProviderFailureDisposition:
    """Classify once at the provider boundary.

    Request defects stop the chain. Provider health, account, configuration, or
    forced-contract failures advance to the next configured provider. Only
    transient health failures count toward the circuit breaker.
    """
    if forced_contract_violation:
        return ProviderFailureDisposition(ProviderFailureKind.CAPABILITY_UNAVAILABLE, True, False)

    names = {cls.__name__ for cls in type(exc).__mro__}
    status = _status_code_from(exc)
    # Judged on THIS exception's own structured reply: a wrapper that only
    # quotes another leg's billing text is not itself an unfunded account.
    if account_cannot_pay(exc, structured_only=True):
        return ProviderFailureDisposition(
            ProviderFailureKind.ACCOUNT_UNAVAILABLE, True, False, status=status
        )
    if (
        classify_error(exc) is ErrorClass.TRANSIENT
        or status in _TRANSIENT_STATUS
        or (isinstance(status, int) and 500 <= status < 600)
        or names.intersection(_TRANSIENT_CLASS_NAMES)
    ):
        return ProviderFailureDisposition(
            ProviderFailureKind.TRANSIENT_UNAVAILABLE, True, True, status=status
        )

    envelope = _structured_error_text(exc)

    # A 404 is the provider saying the configured model or endpoint does not
    # exist for this request (OpenAI `model_not_found`). That is configuration,
    # not an account that cannot pay or authenticate: it was reported as
    # PROVIDER_AUTH_FAILURE, classed transient, and a paid Retry was offered
    # that meets the same 404 (DPB-6). Same leg behaviour (advance, no breaker).
    if status == 404 or names.intersection({"NotFoundError"}):
        return ProviderFailureDisposition(
            ProviderFailureKind.CAPABILITY_UNAVAILABLE, True, False, status=status
        )
    if status in {401, 403} or names.intersection(
        {"AuthenticationError", "PermissionDeniedError"}
    ):
        return ProviderFailureDisposition(
            ProviderFailureKind.ACCOUNT_UNAVAILABLE, True, False, status=status
        )
    if status == 400 and any(marker in envelope for marker in _ACCOUNT_UNAVAILABLE_MARKERS):
        return ProviderFailureDisposition(
            ProviderFailureKind.ACCOUNT_UNAVAILABLE, True, False, status=status
        )
    if status == 400 and any(marker in envelope for marker in _CAPABILITY_MARKERS):
        return ProviderFailureDisposition(
            ProviderFailureKind.CAPABILITY_UNAVAILABLE, True, False, status=status
        )
    if status is not None and 400 <= status < 500:
        return ProviderFailureDisposition(
            ProviderFailureKind.REQUEST_INVALID, False, False, status=status
        )
    return ProviderFailureDisposition(ProviderFailureKind.UNKNOWN, False, False, status=status)


def classify_error(exc: BaseException) -> ErrorClass:
    """Return the :class:`ErrorClass` for an exception from an Anthropic call.

    Prefers typed classification over string inspection. The classifier is
    deterministic and side-effect-free — safe to call from hot paths.
    """
    if exc is None:
        return ErrorClass.UNKNOWN

    # --- Timeouts (language-level) ---
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return ErrorClass.TRANSIENT

    # --- Anthropic typed exceptions ---
    if _ANTHROPIC_AVAILABLE:
        # Rate limit: always transient by definition (server is saying "retry later").
        if isinstance(exc, getattr(anthropic, "RateLimitError", ())):
            return ErrorClass.TRANSIENT
        # Network timeout (subclass of APIConnectionError): transient.
        if isinstance(exc, getattr(anthropic, "APITimeoutError", ())):
            return ErrorClass.TRANSIENT
        # Connection errors: transient — the request never reached the API.
        if isinstance(exc, getattr(anthropic, "APIConnectionError", ())):
            return ErrorClass.TRANSIENT
        # 5xx from the server: transient.
        if isinstance(exc, getattr(anthropic, "InternalServerError", ())):
            return ErrorClass.TRANSIENT

        # Explicit 4xx types: non-transient.
        for name in (
            "BadRequestError",
            "AuthenticationError",
            "PermissionDeniedError",
            "NotFoundError",
            "UnprocessableEntityError",
            "ConflictError",
        ):
            cls = getattr(anthropic, name, None)
            if cls is not None and isinstance(exc, cls):
                return ErrorClass.NON_TRANSIENT

        # APIStatusError with a numeric status_code we can bucket.
        api_status = getattr(anthropic, "APIStatusError", None)
        if api_status is not None and isinstance(exc, api_status):
            code = _status_code_from(exc)
            if code is not None:
                if code in _TRANSIENT_STATUS:
                    return ErrorClass.TRANSIENT
                if code in _NON_TRANSIENT_STATUS:
                    return ErrorClass.NON_TRANSIENT
                # 4xx we don't explicitly know about: treat as non-transient
                # (400-499 are all client-side).
                if 400 <= code < 500:
                    return ErrorClass.NON_TRANSIENT
                # 5xx we don't explicitly know about: transient.
                if 500 <= code < 600:
                    return ErrorClass.TRANSIENT

    # --- OpenAI typed exceptions ---
    if _OPENAI_AVAILABLE:
        if isinstance(exc, getattr(openai, "RateLimitError", ())):
            return ErrorClass.TRANSIENT
        if isinstance(exc, getattr(openai, "APITimeoutError", ())):
            return ErrorClass.TRANSIENT
        if isinstance(exc, getattr(openai, "APIConnectionError", ())):
            return ErrorClass.TRANSIENT
        if isinstance(exc, getattr(openai, "InternalServerError", ())):
            return ErrorClass.TRANSIENT

        for name in (
            "BadRequestError",
            "AuthenticationError",
            "PermissionDeniedError",
            "NotFoundError",
            "UnprocessableEntityError",
            "ConflictError",
        ):
            cls = getattr(openai, name, None)
            if cls is not None and isinstance(exc, cls):
                return ErrorClass.NON_TRANSIENT

        api_status = getattr(openai, "APIStatusError", None)
        if api_status is not None and isinstance(exc, api_status):
            code = _status_code_from(exc)
            if code is not None:
                if code in _TRANSIENT_STATUS:
                    return ErrorClass.TRANSIENT
                if code in _NON_TRANSIENT_STATUS:
                    return ErrorClass.NON_TRANSIENT
                if 400 <= code < 500:
                    return ErrorClass.NON_TRANSIENT
                if 500 <= code < 600:
                    return ErrorClass.TRANSIENT

    # --- Last resort: the TEXT of a provider/transport exception ---
    # Only an exception that came from the provider or its transport is read,
    # and a status only where the text states one ("Error code: 503", "HTTP
    # 503", "status 503"). The fallback used to search ANY exception's message
    # for the substrings "429"/"500"/"503" and words like "timeout", so a local
    # ValueError("schema has 1500 properties"), a KeyError for "NEURO_5029_X" or
    # a JSONDecodeError at "column 5009" became a TRANSIENT provider outage and
    # bought a paid retry for a defect in our own code (DPB-5).
    if not _from_provider_boundary(exc):
        return ErrorClass.UNKNOWN
    err_str = str(exc).lower()
    stated = _STATED_STATUS.search(err_str)
    if stated:
        code = int(stated.group(1))
        if code in _TRANSIENT_STATUS or 500 <= code < 600:
            return ErrorClass.TRANSIENT
        if code in _NON_TRANSIENT_STATUS or 400 <= code < 500:
            return ErrorClass.NON_TRANSIENT
    if any(kw in err_str for kw in _TRANSIENT_KEYWORDS):
        return ErrorClass.TRANSIENT

    return ErrorClass.UNKNOWN


# A status is read from text only where it is stated as one.
_STATED_STATUS = re.compile(r"(?:error code|status(?: code)?|http(?:/\d(?:\.\d)?)?)\s*[:=]?\s*(\d{3})\b")

# Modules whose exceptions come from the provider SDK or the network stack.
_PROVIDER_MODULES = ("openai", "anthropic", "google", "httpx", "httpcore", "ssl", "h11", "h2", "aiohttp")


def _from_provider_boundary(exc: BaseException) -> bool:
    """True for an exception raised by the provider SDK or its transport.

    Engine wrappers that carry a provider failure keep its status/response or
    chain it as their cause; the cause is classified on its own. A plain local
    exception (ValueError, KeyError, JSONDecodeError, RuntimeError, ...) is not
    a provider reply, whatever digits or words its message contains.
    """
    if _status_code_from(exc) is not None or getattr(exc, "response", None) is not None:
        return True
    if isinstance(getattr(exc, "body", None), dict):
        return True
    module = type(exc).__module__ or ""
    if module.startswith(_PROVIDER_MODULES):
        return True
    names = {cls.__name__ for cls in type(exc).__mro__}
    return bool(names.intersection(_TRANSIENT_CLASS_NAMES)) or isinstance(exc, ConnectionError)


def is_transient(exc: BaseException) -> bool:
    """Convenience: True iff the exception is classified as TRANSIENT."""
    return classify_error(exc) is ErrorClass.TRANSIENT


def should_retry(exc: BaseException) -> bool:
    """Retry only transient errors. UNKNOWN is treated as non-retryable to
    avoid retry storms on unexpected error shapes."""
    return classify_error(exc) is ErrorClass.TRANSIENT


def should_count_for_breaker(exc: BaseException) -> bool:
    """A circuit breaker's purpose is to protect against *provider* outages.

    Request-side defects (400, 401, 404 …) are caller bugs — counting them
    opens the breaker on bugs that affect every caller equally and punishes
    subsequent retries that would have been valid.
    """
    return classify_error(exc) is ErrorClass.TRANSIENT
