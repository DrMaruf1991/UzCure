"""
Common / Base Schemas
=====================
Shared Pydantic models reused across multiple endpoints.
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class TimestampMixin(BaseModel):
    """Mixin providing created_at and updated_at fields."""

    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class StatusMessageResponse(BaseModel):
    """Generic status + message response used by many endpoints."""

    status: str = Field(description="Operation status (e.g. 'ok', 'success', 'error')")
    message: Optional[str] = Field(default=None, description="Human-readable message")


class LogoutResponse(BaseModel):
    """Response after successful logout."""

    status: str = Field(
        default="logged_out",
        description="Always 'logged_out' on success",
    )
    message: str = Field(
        default="Session invalidated",
        description="Confirmation message",
    )


class ErrorDetail(BaseModel):
    """Structured error detail for API error responses."""

    code: str = Field(description="Machine-readable error code (e.g. VALIDATION_ERROR)")
    message: str = Field(description="Human-readable error message")
    details: Optional[list] = Field(default=None, description="Additional error details")
    request_id: Optional[str] = Field(default=None, description="Request ID for tracing")


class ErrorResponse(BaseModel):
    """Standard API error response envelope."""

    success: bool = Field(default=False)
    error: ErrorDetail
