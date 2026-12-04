"""Provider cause classification without persisting arbitrary error prose."""

from __future__ import annotations

from typing import Any

from app.core.db_retry import is_db_outage
from app.features.plan_generation.domain.errors import (
    ContextOverflowError,
    LLMTimeoutError,
    ToolCallMissingError,
)
from app.services.llm_error_classifier import ProviderFailureKind, classify_provider_failure


MESSAGES = {
    "GENERATION_SPEND_CAP_REACHED": (
        "Generation reached its token or cost reservation limit. No additional provider "
        "request was sent; review the recorded budget before starting new work."
    ),
    "LLM_RUNTIME_DEPENDENCY_MISSING": "The generation service is missing a required runtime component. Operator repair is required before retrying.",
    "LLM_POSTPROCESSING_ERROR": "The completed model response could not be processed by the generation service. Operator repair is required before retrying.",
    "EVIDENCE_SOURCE_UNREACHABLE": "Published evidence sources could not be reached. No plan was authored; restore retrieval before retrying.",
    "PROVIDER_AUTH_FAILURE": "A generation provider account needs attention before generation can continue.",
    "PROVIDER_RATE_LIMIT": "Generation provider capacity is temporarily unavailable; wait before retrying.",
    "PROVIDER_5XX": "A generation provider returned a server error.",
    "PROVIDER_TIMEOUT": "A generation provider did not respond within the permitted time.",
    "PROVIDER_UNAVAILABLE": "The generation service connection was interrupted or unavailable. No verified plan is available.",
    "PROVIDER_REQUEST_INVALID": "The configured provider could not process this request shape.",
    "LLM_TIMEOUT": "The model call exceeded its bounded execution time.",
    "LLM_TRUNCATED": "The structured model response exceeded its output capacity after bounded recovery.",
    "LLM_DEGENERATE_OUTPUT": (
        "The generation provider produced degenerate output (an unbroken run of blank "
        "characters instead of the plan), and the remaining generation time could not fund "
        "another attempt. The case itself was not the cause; a new generation can succeed."
    ),
    "CONTEXT_OVERFLOW": "The complete clinical input exceeds the supported model context; no text was silently removed.",
    "TOOL_CALL_MISSING": "The model did not return a complete structured response after bounded recovery.",
    "CANDIDATE_DISPATCH_UNRESOLVED": (
        "An interrupted provider request has an unconfirmed outcome and may have been billed. "
        "This attempt resumes only from a confirmed answer, so that request is never sent twice; "
        "a new generation for this patient can start once the request can no longer be in flight."
    ),
    "CANDIDATE_RECOVERY_EXHAUSTED": "The durable technical recovery budget is exhausted; review the technical cause before retrying.",
    "CANDIDATE_JOB_BUDGET_BOUNDARY": "Generation is continuing from completed stages under a fresh bounded worker lease.",
    "CANDIDATE_TECHNICAL_FAILURE": "Generation needs technical recovery before a plan can be reviewed.",
    "CONTRACT_CHANGED": "This generation's prompts, schemas or clinical policy changed after it started. A retry is a full new run under the current version.",
    "DATABASE_UNAVAILABLE": "The database was unreachable for longer than a minute while the generation ran; retry once it is back.",
    "PHYSICAL_CALL_CAP_REACHED": (
        "Generation reached its processing limit before a verified plan was ready. "
        "Review the case before starting a new generation."
    ),
    "UNLEDGERED_DISPATCH": (
        "A provider request was refused because no spend ledger was open for it; nothing "
        "was sent. Operator repair is required: paid requests run only inside a claimed "
        "job or an evaluation run."
    ),
}


def technical_failure_summary(exc: BaseException | None) -> dict[str, Any]:
    """Inspect a bounded cause chain in memory; retain only structural facts.

    SDK error prose may echo source text. Classify it when necessary but never
    copy it into the public error/ordinary diagnostic columns.
    """
    causes = []
    choices = []
    seen = set()
    while exc is not None and len(causes) < 8 and id(exc) not in seen:
        seen.add(id(exc))
        raw_code = str(getattr(exc, "code", "") or "")
        status = getattr(exc, "status_code", None)
        if status is None:
            status = getattr(getattr(exc, "response", None), "status_code", None)
        safe_status = status if isinstance(status, int) and 100 <= status <= 599 else None
        code = raw_code if raw_code in MESSAGES else None
        if code is None and isinstance(exc, ImportError):
            code = "LLM_RUNTIME_DEPENDENCY_MISSING"
        if code is None and isinstance(exc, ContextOverflowError):
            code = "CONTEXT_OVERFLOW"
        if code is None and isinstance(exc, LLMTimeoutError):
            code = "LLM_TIMEOUT"
        if code is None and isinstance(exc, TimeoutError):
            code = "PROVIDER_TIMEOUT"
        if code is None and isinstance(exc, ToolCallMissingError):
            code = "TOOL_CALL_MISSING"
        if code is None and is_db_outage(exc):
            code = "DATABASE_UNAVAILABLE"
        provider_shaped = safe_status is not None or type(exc).__module__.startswith(
            ("openai", "anthropic", "google", "httpx", "httpcore")
        )
        if code is None and provider_shaped:
            names = {kind.__name__ for kind in type(exc).__mro__}
            # A connection reset is not evidence that a deadline expired.
            # Preserve typed timeouts, without parsing or persisting SDK prose.
            if names.intersection(
                {
                    "APITimeoutError",
                    "TimeoutException",
                    "ConnectTimeout",
                    "ReadTimeout",
                    "WriteTimeout",
                    "PoolTimeout",
                }
            ):
                code = "PROVIDER_TIMEOUT"
            elif names.intersection(
                {
                    "NetworkError",
                    "ConnectError",
                    "ReadError",
                    "WriteError",
                    "CloseError",
                    "RemoteProtocolError",
                }
            ):
                code = "PROVIDER_UNAVAILABLE"
        if code is None and provider_shaped:
            disposition = classify_provider_failure(exc)
            if safe_status == 402 or disposition.kind == ProviderFailureKind.ACCOUNT_UNAVAILABLE:
                code = "PROVIDER_AUTH_FAILURE"
            elif disposition.kind == ProviderFailureKind.TRANSIENT_UNAVAILABLE:
                code = (
                    "PROVIDER_RATE_LIMIT"
                    if safe_status == 429
                    else "PROVIDER_5XX"
                    if safe_status and safe_status >= 500
                    else "PROVIDER_TIMEOUT"
                    if safe_status == 408
                    else "PROVIDER_UNAVAILABLE"
                )
            elif disposition.kind in {
                ProviderFailureKind.CAPABILITY_UNAVAILABLE,
                ProviderFailureKind.REQUEST_INVALID,
            }:
                code = "PROVIDER_REQUEST_INVALID"
        causes.append({"error_type": type(exc).__name__, "status": safe_status, "code": code})
        if code:
            choices.append(code)
        exc = exc.__cause__ or exc.__context__
    # The innermost classified provider cause is more useful than an outer
    # chain-exhausted wrapper. Never parse the wrapper's concatenated leg text.
    # A budget handoff can arise while handling a completed 429 response.
    # Preserve the deterministic local continuation signal, rather than
    # replacing it with the older transport cause and terminal-failing the job.
    code = (
        "CANDIDATE_JOB_BUDGET_BOUNDARY"
        if "CANDIDATE_JOB_BUDGET_BOUNDARY" in choices
        else "GENERATION_SPEND_CAP_REACHED"
        if "GENERATION_SPEND_CAP_REACHED" in choices
        else "PHYSICAL_CALL_CAP_REACHED"
        if "PHYSICAL_CALL_CAP_REACHED" in choices
        else "LLM_POSTPROCESSING_ERROR"
        if "LLM_POSTPROCESSING_ERROR" in choices
        else choices[-1]
        if choices
        else "CANDIDATE_TECHNICAL_FAILURE"
    )
    return {"code": code, "message": MESSAGES[code], "causes": causes}
