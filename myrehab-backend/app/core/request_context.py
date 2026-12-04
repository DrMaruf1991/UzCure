"""Request-scoped context helpers for structured logging."""

from contextvars import ContextVar, Token
import re

_request_id_ctx: ContextVar[str] = ContextVar("request_id", default="")
_lang_ctx: ContextVar[str] = ContextVar("request_lang", default="en")
_generation_ctx: ContextVar[tuple[str, str]] = ContextVar("generation_log_context", default=("", ""))


def valid_request_id(value: str) -> str:
    """Only the UUID identity contract may cross request/log/job boundaries."""
    return value if isinstance(value, str) and re.fullmatch(
        r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", value
    ) else ""


def get_generation_context() -> tuple[str, str]:
    return _generation_ctx.get()


def set_generation_context(job_id: str, trace_id: str) -> Token:
    return _generation_ctx.set((valid_request_id(job_id), trace_id if re.fullmatch(r"[0-9a-f]{32}", trace_id) and trace_id != "0"*32 else ""))


def reset_generation_context(token: Token) -> None:
    _generation_ctx.reset(token)


def set_request_id(request_id: str) -> Token:
    """Set request_id for the current async context and return reset token."""
    return _request_id_ctx.set(request_id)


def get_request_id() -> str:
    """Get request_id for the current async context."""
    return _request_id_ctx.get("")


def reset_request_id(token: Token) -> None:
    """Reset request_id to previous value using token returned by set_request_id."""
    _request_id_ctx.reset(token)


def set_request_lang(lang: str) -> Token:
    """Set request language for the current async context. Returns reset token."""
    return _lang_ctx.set(lang)


def get_request_lang() -> str:
    """Get request language from the current async context (defaults to 'en')."""
    return _lang_ctx.get("en")


def reset_request_lang(token: Token) -> None:
    _lang_ctx.reset(token)
