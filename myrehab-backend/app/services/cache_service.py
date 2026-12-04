"""
Redis Cache Service — UzCure
==============================
Lightweight cache utility for non-PHI data.

HIPAA COMPLIANCE NOTICE
───────────────────────
NEVER cache Protected Health Information (PHI) in Redis.
PHI includes: patient name, phone number, date of birth, address,
diagnosis text (free-form), medication names with patient identifiers,
any field that could identify an individual.

SAFE to cache (de-identified structural data):
  - plan_id, plan status, phase numbers
  - exercise list structure (exercise_id, sets, reps — not tied to identity)
  - aggregated dashboard metrics (counts, not individual records with names)
  - guideline/reference data (no patient link)

NEVER cache:
  - Patient name, phone, email, DOB
  - Diagnosis narrative text tied to a patient_id in the same record
  - Comorbidities or medication lists with patient identifiers
  - Free-form clinical notes

Key pattern: "myrehab:{entity}:{id}" or "myrehab:{entity}:{id}:{subkey}"
"""

import json
import logging
import os
from typing import Optional

import redis

from app.core.config import settings

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# TTL constants (seconds)
# ---------------------------------------------------------------------------
ACTIVE_PLAN_TTL = 300  # 5 minutes — patient's current active plan
DASHBOARD_STATS_TTL = 120  # 2 minutes — doctor dashboard aggregates
EXERCISE_REGISTRY_TTL = 3600  # 1 hour   — reserved for future exercise cache
GUIDELINE_TTL = 86400  # 24 hours  — static guideline/reference data

# ---------------------------------------------------------------------------
# Key builders
# ---------------------------------------------------------------------------


def active_plan_key(patient_id: int) -> str:
    """Cache key for a patient's active plan structure."""
    return f"myrehab:active_plan:{patient_id}"


def dashboard_stats_key(doctor_id: int, clinic_id: int) -> str:
    """Cache key for a doctor's dashboard stats within a clinic."""
    return f"myrehab:dashboard_stats:{doctor_id}:{clinic_id}"


# ---------------------------------------------------------------------------
# Redis client — lazy singleton
# ---------------------------------------------------------------------------
_redis_client: Optional[redis.Redis] = None
_redis_available: bool = True  # optimistic; set False on repeated failures


def get_redis_client() -> Optional[redis.Redis]:
    """
    Return a Redis client, or None if Redis is unavailable.

    Uses lazy initialisation and a single global instance (thread-safe for
    reads; worst case two threads both initialise — harmless).
    Mirrors the pattern used in app/core/rate_limit.py.
    """
    global _redis_client, _redis_available

    if _redis_client is not None:
        return _redis_client

    if not _redis_available:
        return None

    if not os.getenv("REDIS_URL"):
        # Nothing configured: never dial the settings default (redis:6379).
        _redis_available = False
        return None

    try:
        client = redis.from_url(
            settings.build_redis_url(),
            decode_responses=True,
            socket_connect_timeout=2,
            socket_timeout=2,
        )
        client.ping()
        _redis_client = client
        logger.info("[cache_service] Redis connection established.")
        return _redis_client
    except Exception as exc:
        logger.warning("[cache_service] Redis unavailable, cache disabled: %s", exc)
        _redis_available = False
        return None


# ---------------------------------------------------------------------------
# Core operations — all non-fatal
# ---------------------------------------------------------------------------


def get_cached(key: str) -> Optional[dict]:
    """
    Retrieve a cached dict by key.

    Returns None on cache miss, Redis error, or JSON decode failure.
    Never raises — callers must handle None as a cache miss.
    """
    client = get_redis_client()
    if client is None:
        return None
    try:
        raw = client.get(key)
        if raw is None:
            return None
        return json.loads(raw)
    except Exception as exc:
        logger.debug("[cache_service] get_cached(%s) error: %s", key, exc)
        return None


def set_cached(key: str, value: dict, ttl: int) -> None:
    """
    Store a dict in Redis with the given TTL (seconds).

    Non-fatal — logs a warning on failure and continues.
    """
    client = get_redis_client()
    if client is None:
        return
    try:
        client.setex(key, ttl, json.dumps(value, default=str))
    except Exception as exc:
        logger.warning("[cache_service] set_cached(%s) error: %s", key, exc)


def invalidate(key: str) -> None:
    """
    Delete a single cache key.

    Non-fatal — silently ignores errors.
    """
    client = get_redis_client()
    if client is None:
        return
    try:
        client.delete(key)
    except Exception as exc:
        logger.warning("[cache_service] invalidate(%s) error: %s", key, exc)


def invalidate_pattern(pattern: str) -> None:
    """
    Delete all keys matching a glob pattern using SCAN + DEL.

    Uses SCAN to avoid blocking the Redis server (avoids KEYS command).
    Non-fatal — logs a warning on failure and continues.

    Example: invalidate_pattern("myrehab:active_plan:*")
    """
    client = get_redis_client()
    if client is None:
        return
    try:
        cursor = 0
        deleted = 0
        while True:
            cursor, keys = client.scan(cursor, match=pattern, count=100)
            if keys:
                client.delete(*keys)
                deleted += len(keys)
            if cursor == 0:
                break
        if deleted:
            logger.debug("[cache_service] invalidate_pattern(%s) deleted %d keys", pattern, deleted)
    except Exception as exc:
        logger.warning("[cache_service] invalidate_pattern(%s) error: %s", pattern, exc)
