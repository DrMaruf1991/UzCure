"""Worker-free lifecycle for the separately deployed mobile API service."""

from __future__ import annotations

import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.secure_logging import setup_secure_logging

logger = logging.getLogger(__name__)


def validate_mobile_security() -> None:
    """Prove encryption round-trips and production PostgreSQL uses TLS."""
    from app.core.config import settings
    from app.core.encryption import get_encryptor

    encryptor = get_encryptor()
    plaintext = "mobile_phi_startup_check"
    if encryptor.decrypt(encryptor.encrypt(plaintext)) != plaintext:
        raise RuntimeError("mobile PHI encryption round-trip failed")

    if settings.is_production and settings.DATABASE_URL.lower().startswith("postgresql"):
        sslmode = os.getenv("DB_SSLMODE", "require").lower()
        if sslmode not in {"require", "verify-ca", "verify-full"}:
            raise RuntimeError("mobile PostgreSQL connection must require TLS")


def preload_mobile_read_cache() -> dict[str, object]:
    """Populate the exercise read cache without mutating domain or schema state."""
    db = None
    try:
        from app.db.database import SessionLocal
        from app.services import db_exercise_registry

        db = SessionLocal()
        db_exercise_registry.refresh_cache(db)
        return {
            "status": "ok",
            "exercise_count": len(db_exercise_registry._exercise_cache),
        }
    except Exception as exc:  # noqa: BLE001 - readiness reports degraded cache state
        logger.warning("mobile exercise read-cache preload failed: %s", exc)
        return {"status": "degraded", "error": "exercise_cache_unavailable"}
    finally:
        if db is not None:
            db.close()


def close_mobile_resources() -> None:
    """Release only connection pools owned by this mobile process."""
    try:
        from app.core.rate_middleware import _manager as rate_manager

        redis_limiter = rate_manager._redis_limiter
        if redis_limiter is not None and redis_limiter._client is not None:
            redis_limiter._client.close()
            redis_limiter._client = None
    except Exception as exc:  # noqa: BLE001 - continue to DB cleanup
        logger.error("mobile rate-limit resource cleanup failed: %s", exc)

    try:
        from app.db.database import app_engine, engine

        disposed: set[int] = set()
        for db_engine in (app_engine, engine):
            if id(db_engine) not in disposed:
                db_engine.dispose()
                disposed.add(id(db_engine))
    except Exception as exc:  # noqa: BLE001 - shutdown must continue
        logger.error("mobile database pool cleanup failed: %s", exc)


@asynccontextmanager
async def mobile_lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Initialize security/read state without starting full-service owners."""
    app.state.service_role = "mobile_api"
    validate_mobile_security()
    setup_secure_logging()
    app.state.mobile_read_cache = preload_mobile_read_cache()
    try:
        yield
    finally:
        close_mobile_resources()
