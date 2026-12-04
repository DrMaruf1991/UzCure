"""
Unified Exception Handler
=========================
API-001: Provides consistent error responses across ALL endpoints.

Every error response follows this format:
{
    "success": false,
    "error": {
        "code": "VALIDATION_ERROR",
        "message": "Human readable message",
        "details": [...],
        "request_id": "uuid-from-middleware"
    }
}

HIPAA compliance:
- Stack traces are NEVER sent to the client (even in debug mode)
- PHI is NEVER included in error messages
- Full error details are logged server-side with request_id for correlation

C-09 (original), API-001 (unified format)
"""

import re
import logging
import secrets
from typing import Any, Dict, List, Optional

from fastapi import HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from slowapi.errors import RateLimitExceeded
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.messages import MessageKey, get_message

logger = logging.getLogger(__name__)


# =============================================================================
# Standard error codes
# =============================================================================

ERROR_CODE_MAP: Dict[int, str] = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "CONFLICT",
    410: "GONE",
    413: "PAYLOAD_TOO_LARGE",
    422: "VALIDATION_ERROR",
    429: "RATE_LIMITED",
    500: "INTERNAL_ERROR",
    502: "BAD_GATEWAY",
    503: "SERVICE_UNAVAILABLE",
    504: "GATEWAY_TIMEOUT",
}


# =============================================================================
# AppException — semantic error with stable machine-readable code
# =============================================================================


class AppException(HTTPException):
    """
    HTTP exception with a machine-readable business code.

    The ``message_key`` enum member name becomes the envelope ``error.code`` so
    the frontend can disambiguate business errors without parsing the message.
    Use the ``.not_found`` / ``.forbidden`` / ``.bad_request`` / ``.conflict`` /
    ``.unauthorized`` / ``.validation`` / ``.unprocessable`` classmethods at
    call sites instead of picking status codes by hand.

    Example::

        raise AppException.conflict(MessageKey.BASELINE_EXISTS)
        # → 409 Conflict, code="BASELINE_EXISTS"
    """

    def __init__(
        self,
        *,
        status_code: int,
        message_key: MessageKey,
        lang: str = "en",
        headers: Optional[Dict[str, str]] = None,
        details: Optional[List[Any]] = None,
    ) -> None:
        self.message_key = message_key
        self.details = details or []
        super().__init__(
            status_code=status_code,
            detail=get_message(message_key, lang=lang),
            headers=headers,
        )

    @property
    def code(self) -> str:
        """Stable uppercase code derived from the MessageKey name."""
        return self.message_key.name

    @classmethod
    def bad_request(cls, key: MessageKey, **kw: Any) -> "AppException":
        return cls(status_code=status.HTTP_400_BAD_REQUEST, message_key=key, **kw)

    @classmethod
    def unauthorized(cls, key: MessageKey, **kw: Any) -> "AppException":
        return cls(status_code=status.HTTP_401_UNAUTHORIZED, message_key=key, **kw)

    @classmethod
    def forbidden(cls, key: MessageKey, **kw: Any) -> "AppException":
        return cls(status_code=status.HTTP_403_FORBIDDEN, message_key=key, **kw)

    @classmethod
    def not_found(cls, key: MessageKey, **kw: Any) -> "AppException":
        return cls(status_code=status.HTTP_404_NOT_FOUND, message_key=key, **kw)

    @classmethod
    def conflict(cls, key: MessageKey, **kw: Any) -> "AppException":
        return cls(status_code=status.HTTP_409_CONFLICT, message_key=key, **kw)

    @classmethod
    def unprocessable(cls, key: MessageKey, **kw: Any) -> "AppException":
        return cls(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, message_key=key, **kw)


def _get_request_id(request: Request) -> str:
    """Extract request_id from request state (set by RequestIDMiddleware)."""
    return getattr(getattr(request, "state", None), "request_id", "")


def _build_error_response(
    status_code: int,
    code: str,
    message: str,
    details: Optional[List[Any]] = None,
    request_id: str = "",
    fault: str = "",
    cause: str = "",
    request: Optional[Request] = None,
) -> JSONResponse:
    """Build a standardized error response.

    `fault` is the EXCEPTION CLASS NAME (e.g. "OperationalError", "TimeoutError"),
    echoed only to an operator holding the internal probe secret.

    Why it exists
    -------------
    Every database failure collapses to "A database error occurred", and the
    exception type is logged at ERROR — but this App Service's log stream serves
    Kudu traces, not the app container's stdout, so that line is unreachable in
    production (the same limitation `_cause_chain` in plan_generation was written
    around). A reproducible 14%-of-requests 500 was therefore undiagnosable: the
    response said "database error" and nothing said WHICH.

    A class name is not a message, a query, or PHI. It is gated behind
    X-Internal-Probe anyway, so patients and attackers see exactly what they saw
    before.
    """
    error: Dict[str, Any] = {
        "code": code,
        "message": message,
        "details": details or [],
        "request_id": request_id,
    }
    if fault and _internal_probe_ok(request):
        error["fault"] = fault
        if cause:
            error["cause"] = cause
    return JSONResponse(
        status_code=status_code,
        content={"success": False, "error": error},
    )


def _fault_cause(exc: BaseException, *, limit: int = 3) -> str:
    """Flatten the `raise ... from ...` chain into one short operator string.

    Same shape as plan_generation._cause_chain, and for the same reason: the
    class name alone cannot separate "server closed the connection unexpectedly"
    from "SSL SYSCALL error: EOF detected" from "remaining connection slots are
    reserved" — all three arrive as OperationalError and need different fixes.

    PHI-safe by construction: driver connection errors carry host/socket state,
    not row data, and each link is truncated hard. Emitted only behind the
    internal probe secret.
    """
    parts: list[str] = []
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and len(parts) < limit and id(cur) not in seen:
        seen.add(id(cur))
        text = " ".join(str(cur).split())[:180]
        parts.append(f"{type(cur).__name__}: {text}")
        cur = cur.__cause__ or cur.__context__
    return " <- ".join(parts)


def _internal_probe_ok(request: Optional[Request]) -> bool:
    """True when the caller proved they are an operator, not a user."""
    if request is None:
        return False
    try:
        from app.core.config import settings

        supplied = request.headers.get("X-Internal-Probe") or ""
        expected = getattr(settings, "CRON_SECRET", "") or ""
        if not supplied or not expected:
            return False
        return secrets.compare_digest(supplied, expected)
    except Exception:  # noqa: BLE001 — diagnostics must never break error handling
        return False


# =============================================================================
# Exception handlers to register on the FastAPI app
# =============================================================================


_MACHINE_CODE = re.compile(r"[A-Z][A-Z0-9_]{2,63}")


async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    """
    Handle FastAPI HTTPException with unified format.

    AppException instances carry a semantic code (e.g. ``BASELINE_EXISTS``)
    in addition to the HTTP status. Plain HTTPException falls back to the
    HTTP-status mapping (``BAD_REQUEST``, ``NOT_FOUND``, …).
    """
    request_id = _get_request_id(request)

    if isinstance(exc, AppException):
        error_code = exc.code
        details = list(exc.details)
    else:
        error_code = ERROR_CODE_MAP.get(exc.status_code, "ERROR")
        details = []

    # Sanitize the detail message -- never include PHI
    detail_message = str(exc.detail) if exc.detail else "An error occurred"

    # A STRUCTURED DETAIL KEEPS ITS OWN CODE. Routes raise
    # HTTPException(detail={"code": "CANDIDATE_DISPATCH_UNRESOLVED", "message": ...});
    # mapped by status alone it reached the client as "CONFLICT" with the dict
    # printed by str() as the message, so the doctor read the generic sentence
    # and a Python repr. Only an UPPER_SNAKE code replaces the status mapping.
    if not isinstance(exc, AppException) and isinstance(exc.detail, dict):
        structured_code = exc.detail.get("code")
        if isinstance(structured_code, str) and _MACHINE_CODE.fullmatch(structured_code):
            error_code = structured_code
        structured_message = exc.detail.get("message")
        if isinstance(structured_message, str) and structured_message.strip():
            detail_message = structured_message
        # Structured details travel too (e.g. the source and line of each
        # PATIENT_LABEL_AMBIGUOUS line); only flat scalar records, so a route
        # cannot pass an object graph or text through this path by accident.
        structured_details = exc.detail.get("details")
        if isinstance(structured_details, list):
            details = [
                dict(row)
                for row in structured_details
                if isinstance(row, dict)
                and all(isinstance(value, (str, int, float, bool)) for value in row.values())
            ]

    logger.warning(
        "HTTP %d on %s: %s",
        exc.status_code,
        request.url.path,
        detail_message,
        extra={
            "request_id": request_id,
            "status_code": exc.status_code,
            "error_code": error_code,
        },
    )

    response = _build_error_response(
        status_code=exc.status_code,
        code=error_code,
        message=detail_message,
        details=details,
        request_id=request_id,
    )

    # The envelope must retain transport semantics supplied by the endpoint,
    # including Retry-After backpressure and WWW-Authenticate challenges.
    if exc.headers:
        response.headers.update(exc.headers)
    return response


async def validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """
    Handle Pydantic RequestValidationError (422).

    Returns structured validation details without exposing internal field paths
    that could leak schema information.
    """
    request_id = _get_request_id(request)

    # Build safe detail list (field location + message, no values that could contain PHI)
    safe_details: List[Dict[str, Any]] = []
    for error in exc.errors():
        loc = error.get("loc", ())
        field_path = " -> ".join(str(part) for part in loc)
        safe_details.append(
            {
                "field": field_path,
                "message": error.get("msg", "Invalid value"),
                "type": error.get("type", "value_error"),
            }
        )

    logger.info(
        "Validation error on %s: %d field(s) invalid",
        request.url.path,
        len(safe_details),
        extra={"request_id": request_id, "errors": safe_details},
    )

    return _build_error_response(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        code="VALIDATION_ERROR",
        message="Request validation failed",
        details=safe_details,
        request_id=request_id,
    )


async def pydantic_validation_handler(request: Request, exc: ValidationError) -> JSONResponse:
    """
    Handle raw Pydantic ValidationError (not wrapped by FastAPI).
    This can happen when validation is done manually in service code.
    """
    request_id = _get_request_id(request)

    safe_details: List[Dict[str, Any]] = []
    for error in exc.errors():
        loc = error.get("loc", ())
        field_path = " -> ".join(str(part) for part in loc)
        safe_details.append(
            {
                "field": field_path,
                "message": error.get("msg", "Invalid value"),
                "type": error.get("type", "value_error"),
            }
        )

    logger.info(
        "Pydantic validation error on %s: %d field(s) invalid",
        request.url.path,
        len(safe_details),
        extra={"request_id": request_id},
    )

    return _build_error_response(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        code="VALIDATION_ERROR",
        message="Data validation failed",
        details=safe_details,
        request_id=request_id,
    )


async def rate_limit_exceeded_handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    """
    Handle slowapi RateLimitExceeded with unified format.
    Replaces the default slowapi handler.
    """
    request_id = _get_request_id(request)

    logger.warning(
        "Rate limit exceeded on %s",
        request.url.path,
        extra={"request_id": request_id},
    )

    return _build_error_response(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        code="RATE_LIMITED",
        message="Rate limit exceeded. Please slow down.",
        request_id=request_id,
    )


# =============================================================================
# Global exception middleware (catches everything that slips through)
# =============================================================================


class GlobalExceptionMiddleware(BaseHTTPMiddleware):
    """
    Middleware to catch ALL unhandled exceptions and return
    consistent JSON error responses.

    HIPAA: Stack traces are NEVER returned to the client.
    Full errors are logged server-side with request_id for correlation.
    """

    def __init__(self, app: Any, debug: bool = False) -> None:
        super().__init__(app)
        self.debug = debug

    async def dispatch(self, request: Request, call_next):  # type: ignore[override]
        try:
            return await call_next(request)
        except Exception as e:
            # Let FastAPI's registered exception handlers deal with known types.
            # BaseHTTPMiddleware catches exceptions *after* handler dispatch,
            # so HTTPException and RequestValidationError should already be handled.
            # But just in case they bubble up through nested middleware:
            if isinstance(e, HTTPException):
                raise
            if isinstance(e, RequestValidationError):
                raise

            request_id = _get_request_id(request)

            # Log full traceback server-side (NEVER sent to client)
            logger.error(
                "Unhandled exception on %s: %s",
                request.url.path,
                type(e).__name__,
                extra={"request_id": request_id},
                exc_info=True,
            )

            # Determine error type for more specific (but safe) responses
            if isinstance(e, IntegrityError):
                return _build_error_response(
                    status_code=status.HTTP_409_CONFLICT,
                    code="CONFLICT",
                    message="A data conflict occurred. The resource may already exist.",
                    request_id=request_id,
                    fault=type(e).__name__,
                    cause=_fault_cause(e),
                    request=request,
                )
            elif isinstance(e, SQLAlchemyError):
                return _build_error_response(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    code="INTERNAL_ERROR",
                    message="A database error occurred. Please try again later.",
                    request_id=request_id,
                    fault=type(e).__name__,
                    cause=_fault_cause(e),
                    request=request,
                )
            elif isinstance(e, ValidationError):
                safe_details: List[Dict[str, Any]] = []
                for error in e.errors():
                    loc = error.get("loc", ())
                    field_path = " -> ".join(str(part) for part in loc)
                    safe_details.append(
                        {
                            "field": field_path,
                            "message": error.get("msg", "Invalid value"),
                            "type": error.get("type", "value_error"),
                        }
                    )
                return _build_error_response(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="VALIDATION_ERROR",
                    message="Data validation failed",
                    details=safe_details,
                    request_id=request_id,
                )
            elif isinstance(e, PermissionError):
                return _build_error_response(
                    status_code=status.HTTP_403_FORBIDDEN,
                    code="FORBIDDEN",
                    message="You do not have permission to perform this action.",
                    request_id=request_id,
                )
            elif isinstance(e, TimeoutError):
                return _build_error_response(
                    status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                    code="GATEWAY_TIMEOUT",
                    message="The request timed out. Please try again.",
                    request_id=request_id,
                )
            elif isinstance(e, ConnectionError):
                return _build_error_response(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    code="SERVICE_UNAVAILABLE",
                    message="A required service is temporarily unavailable.",
                    request_id=request_id,
                )
            else:
                # Generic internal error -- NEVER expose internals
                return _build_error_response(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    code="INTERNAL_ERROR",
                    message="An unexpected error occurred. Please try again later.",
                    request_id=request_id,
                )


def register_exception_handlers(app: Any) -> None:
    """
    Register all exception handlers on the FastAPI application.

    Call this in main.py after creating the app:
        from app.core.exception_handler import register_exception_handlers
        register_exception_handlers(app)
    """
    app.add_exception_handler(HTTPException, http_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(ValidationError, pydantic_validation_handler)
    app.add_exception_handler(RateLimitExceeded, rate_limit_exceeded_handler)
