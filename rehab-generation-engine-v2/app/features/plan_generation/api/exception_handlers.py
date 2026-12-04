"""Domain → HTTP exception mapping for plan_v2.

Registered on the FastAPI app at startup so routes only see clean DTOs and the
use case can raise pure DomainErrors without touching FastAPI types.

Only errors something in app/ constructs are mapped (ledger C5-7): a mapping for
an error nothing raises promised a response no request could produce.
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.features.plan_generation.domain.errors import (
    DomainError,
    GenerationDeadlineExpired,
    CriticalAckRequired,
    JobNotApprovable,
    JobNotFound,
    LLMUpstreamError,
    PatientNotFound,
    PlanLimitExceeded,
    PlanNotDeliverable,
    PlanNotFound,
    SafetyVerdictBlocked,
    SignedArtifactMismatch,
    TenancyViolation,
)


_STATUS_FOR_CODE: dict[type[DomainError], int] = {
    PatientNotFound: 404,
    GenerationDeadlineExpired: 408,
    TenancyViolation: 403,
    PlanLimitExceeded: 409,
    SafetyVerdictBlocked: 422,
    LLMUpstreamError: 502,
    JobNotFound: 404,
    JobNotApprovable: 409,
    SignedArtifactMismatch: 409,
    CriticalAckRequired: 409,
    PlanNotFound: 404,
    PlanNotDeliverable: 409,
}


def register(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    async def _domain_error_handler(_: Request, exc: DomainError) -> JSONResponse:
        status_code = _STATUS_FOR_CODE.get(type(exc), 500)
        body: dict[str, object] = {"code": exc.code, "message": exc.message}
        reason = getattr(exc, "reason", None)
        if reason:
            # v2-api-contract gap 2: a review refusal answers its reason as the
            # message (a code the client localizes, never English prose) with
            # machine details; the outer code and status are unchanged.
            body = {
                "code": exc.code,
                "reason": reason,
                "message": reason,
                "details": dict(getattr(exc, "details", None) or {}),
            }
        return JSONResponse(status_code=status_code, content=body)
