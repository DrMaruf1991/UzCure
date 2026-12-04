"""Health endpoints whose claims are scoped to the reduced mobile service."""

from __future__ import annotations

import hmac
import os
from typing import Optional

from fastapi import APIRouter, FastAPI, Header
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.core.rate_middleware import rate_limiter_condition
from app.db.database import (
    app_engine,
    compute_pool_budget,
    evaluate_pool_budget_against_server,
    read_server_connection_capacity,
)
from app.db.schema_head import get_schema_head_status

router = APIRouter(tags=["Mobile Health"])


def _schema_head_condition() -> dict[str, bool | int]:
    try:
        with app_engine.connect() as connection:
            status = get_schema_head_status(connection)
    except SQLAlchemyError:
        return {"matches": False, "expected_count": 0, "applied_count": 0}
    return {
        "matches": status.matches,
        "expected_count": len(status.expected_heads),
        "applied_count": len(status.applied_heads),
    }


def _db_pool_budget_condition() -> dict[str, object]:
    budget = compute_pool_budget()
    try:
        # The server's own reserve, as the api's probed /health reads it
        # (main.py:1490): max_connections alone overstates what the app role
        # may hold by superuser_reserved_connections + reserved_connections.
        with app_engine.connect() as connection:
            capacity = read_server_connection_capacity(connection, app_engine.url.username)
    except (SQLAlchemyError, TypeError, ValueError):
        return {
            "fits": False,
            "actual_max_connections": None,
            "processes": budget["processes"],
            "worst_case_total": budget["worst_case_total"],
            # Included once in worst_case_total, though mobile never schedules.
            "scheduler_connections": budget["scheduler_connections"],
            "reserved": budget["reserved"],
            "process_source": budget["process_source"],
        }

    evaluated = evaluate_pool_budget_against_server(
        budget, int(capacity["maximum"]), server_capacity=capacity
    )
    return {
        "fits": evaluated["fits"],
        "actual_max_connections": evaluated["actual_max_connections"],
        "processes": evaluated["processes"],
        "worst_case_total": evaluated["worst_case_total"],
        "scheduler_connections": evaluated["scheduler_connections"],
        "reserved": evaluated["reserved"],
        "effective_reserved_connections": evaluated["effective_reserved_connections"],
        "process_source": evaluated["process_source"],
    }


def _shared_rate_limit_condition() -> dict[str, object]:
    condition = rate_limiter_condition()
    from app.core.deployment_class import real_deployment

    shared_required = real_deployment()
    store = condition.get("store")
    store_healthy = bool(store.get("healthy")) if isinstance(store, dict) else False
    ready = not shared_required or (
        condition.get("enforcement_scope") == "shared"
        and condition.get("split_brain") is False
        and store_healthy
    )
    return {
        "ready": ready,
        "required": shared_required,
        "enforcement_scope": condition.get("enforcement_scope", "unknown"),
        "split_brain": bool(condition.get("split_brain", True)),
        "store_healthy": store_healthy,
        "backend": condition.get("decorators", "unknown"),
    }


def _internal_probe_authorized(value: Optional[str]) -> bool:
    secret = settings.CRON_SECRET
    if not secret or not value:
        return False
    return hmac.compare_digest(str(value), str(secret))


@router.get("/health/live", include_in_schema=False)
def mobile_liveness() -> dict[str, str]:
    return {"status": "ok", "service_role": "mobile_api"}


@router.get("/health", include_in_schema=False)
def mobile_health(
    x_internal_probe: Optional[str] = Header(default=None, alias="X-Internal-Probe"),
) -> dict[str, str]:
    payload = {"status": "ok", "service_role": "mobile_api"}
    if _internal_probe_authorized(x_internal_probe):
        payload["commit_sha"] = settings.GIT_COMMIT_SHA
    return payload


@router.get("/health/ready", include_in_schema=False)
def mobile_readiness(
    x_internal_probe: Optional[str] = Header(default=None, alias="X-Internal-Probe"),
) -> JSONResponse:
    schema_head = _schema_head_condition()
    db_pool_budget = _db_pool_budget_condition()
    shared_rate_limit = _shared_rate_limit_condition()
    ready = (
        schema_head["matches"] is True
        and db_pool_budget["fits"] is True
        and shared_rate_limit["ready"] is True
    )
    payload: dict[str, object] = {
        "status": "ok" if ready else "not_ready",
        "service_role": "mobile_api",
    }
    if _internal_probe_authorized(x_internal_probe):
        payload["conditions"] = {
            "schema_head": schema_head,
            "shared_rate_limit": shared_rate_limit,
            "db_pool_budget": db_pool_budget,
        }
    return JSONResponse(status_code=200 if ready else 503, content=payload)


def register_mobile_health_routes(app: FastAPI) -> None:
    app.include_router(router)
