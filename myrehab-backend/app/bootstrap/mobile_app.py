"""FastAPI composition root for the separately deployed mobile service."""

from __future__ import annotations

import logging
import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.bootstrap.mobile_health import register_mobile_health_routes
from app.bootstrap.mobile_lifespan import mobile_lifespan
from app.bootstrap.mobile_routes import register_mobile_routes
from app.core.cors import CLINICAL_EXPOSED_HEADERS, cors_policy
from app.core.exception_handler import GlobalExceptionMiddleware, register_exception_handlers
from app.core.rate_limit import limiter
from app.core.rate_middleware import BurstProtectionMiddleware, RateLimitMiddleware
from app.core.telemetry import init_telemetry
from app.middleware.body_size_limit import BodySizeLimitMiddleware
from app.middleware.csrf import CsrfMiddleware
from app.middleware.request_id import RequestIDMiddleware
from app.middleware.security_headers import SecurityHeadersMiddleware
from app.middleware.workspace_read_only import WorkspaceReadOnlyMiddleware

logger = logging.getLogger(__name__)


def _production_debug_mode() -> bool:
    from app.core.deployment_class import real_deployment

    debug = os.getenv("DEBUG", "false").lower() == "true"
    if debug and real_deployment():
        logger.warning("DEBUG=true on a real deployment - forcing debug=False for security")
        return False
    return debug


def _add_mobile_middleware(app: FastAPI) -> None:
    """Apply the full API's security stack in the same effective order."""
    app.add_middleware(BurstProtectionMiddleware, requests_per_second=20)
    app.add_middleware(BodySizeLimitMiddleware)
    app.add_middleware(GlobalExceptionMiddleware, debug=_production_debug_mode())
    app.add_middleware(RateLimitMiddleware, requests_per_minute=100)
    app.add_middleware(RequestIDMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    if os.getenv("MYREHAB_CSRF_ENABLED", "true").lower() != "false":
        app.add_middleware(CsrfMiddleware)
    app.add_middleware(WorkspaceReadOnlyMiddleware)
    from app.core.deployment_class import real_deployment

    # S1: the loopback/CORS decision is the class's (cors.allows_loopback_origins).
    origins, origin_regex = cors_policy(
        None, os.getenv("CORS_ORIGINS"), os.getenv("CORS_ALLOW_ORIGIN_REGEX")
    )
    if not origins and real_deployment():
        logger.warning("CORS_ORIGINS not set in production - only uzcure.com origins are allowed")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_origin_regex=origin_regex,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=CLINICAL_EXPOSED_HEADERS,
    )


def create_mobile_app() -> FastAPI:
    """Construct a reduced doctor/patient API without importing ``app.main``."""
    init_telemetry()
    from app.core.deployment_class import real_deployment

    is_production = real_deployment()
    app = FastAPI(
        title="UzCure Mobile API",
        version="1.0.0",
        description="Reduced doctor and patient mobile API surface.",
        docs_url=None if is_production else "/docs",
        redoc_url=None if is_production else "/redoc",
        openapi_url=None if is_production else "/openapi.json",
        lifespan=mobile_lifespan,
        redirect_slashes=False,
    )
    from app.core.telemetry import instrument_application
    instrument_application(app)
    _add_mobile_middleware(app)
    app.state.limiter = limiter
    register_exception_handlers(app)
    register_mobile_health_routes(app)
    register_mobile_routes(app)
    return app
