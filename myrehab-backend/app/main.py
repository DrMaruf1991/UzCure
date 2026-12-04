"""
UzCure API - Main Application v6.1.0
=====================================
WITH RATE LIMITING & AUTOMATIC SCHEDULING
"""

import asyncio
import logging
import os


def _real_deployment() -> bool:
    """S1: the one "is this a real deployment?" decision (app.core.deployment_class);
    staging, production and an undeclared class are real. No ENVIRONMENT label decides."""
    from app.core.deployment_class import real_deployment

    return real_deployment()

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Depends, Header, HTTPException
from fastapi import status as http_status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_swagger_ui_html, get_swagger_ui_oauth2_redirect_html
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from app.core.client_ip import client_ip_condition


# Website logging keeps request correlation in every deployment environment.
from app.core.request_logging import configure_request_logging

configure_request_logging()
# Suppress transport-internal request chatter before tracing is configured;
# /health attests `exporter_loggers_muted`. Application logs remain active.
from app.core.config_contract import mute_exporter_loggers as _mute_exporter_loggers

_mute_exporter_loggers()
logger = logging.getLogger(__name__)
# The documented tenant-isolation exceptions now live in app/db/rls.py so that
# /health and the CI coverage gate cannot drift apart. See the comment there.
from app.db.rls import RLS_DOCUMENTED_EXCEPTIONS, TENANT_COLUMNS  # noqa: E402


def _rls_coverage_summary(
    *,
    tenant: int,
    covered: int,
    uncovered: set[str],
) -> dict:
    documented = sorted(uncovered & set(RLS_DOCUMENTED_EXCEPTIONS))
    unaccounted = sorted(uncovered - set(RLS_DOCUMENTED_EXCEPTIONS))
    return {
        "tenant_tables": tenant,
        "tenant_tables_covered": covered,
        "tenant_tables_uncovered": len(uncovered),
        "tenant_tables_documented_exceptions": len(documented),
        "tenant_tables_unaccounted": len(unaccounted),
        "documented_exceptions": documented,
        "unaccounted_tables": unaccounted,
        "coverage_pct": round(100.0 * (covered + len(documented)) / tenant, 1) if tenant else None,
        "fully_covered": tenant > 0 and not unaccounted,
    }


from starlette.requests import Request
from app.middleware.request_id import RequestIDMiddleware as RequestIDMiddleware


# Auth & Core
from app.api.endpoints.auth import router as auth_router
from app.api.endpoints.patients import router as patients_router
from app.api.endpoints.admin import router as admin_router
from app.api.endpoints.phase_progression import router as progression_router
from app.api.endpoints.doctor_patient import router as doctor_patient_router
from app.api.endpoints.plans import router as plans_router
from app.api.endpoints.plan_save import router as plan_save_router
from app.api.endpoints.plan_delivery import router as plan_delivery_router
from app.api.endpoints.nurse_visits import router as nurse_visits_router
from app.api.endpoints.public_client_config import router as public_client_config_router
from app.api.endpoints.public_landing_data import router as public_landing_data_router
from app.api.endpoints.patient_vitals import (
    router as patient_vitals_router,
)  # FEATURE-01: Vitals CRUD
from app.api.endpoints.patient_medications import (
    router as patient_medications_router,
)  # FEATURE-02: Meds CRUD
from app.api.endpoints.patient_allergies import router as patient_allergies_router
from app.api.endpoints.nurse import router as nurse_router
from app.api.endpoints.territory import router as territory_router
from app.api.endpoints.plan_exercises import router as plan_exercises_router
from app.api.endpoints.tasks import router as tasks_router
from app.api.endpoints.sessions import router as sessions_router
from app.api.endpoints.rehab_sessions import router as rehab_sessions_router
from app.api.endpoints.exercises import router as exercises_router
from app.api.endpoints.triage import router as triage_router
from app.api.endpoints.invites import router as invites_router
from app.api.endpoints.messages import router as messages_router
from app.api.endpoints.support import router as support_router
from app.api.endpoints.checkin import router as checkin_router
from app.api.endpoints.actions import router as actions_router
from app.api.endpoints.baseline import router as baseline_router
from app.features.plan_generation.api.routes import router as plan_generation_router
from app.features.plan_generation.api.exception_handlers import (
    register as register_plan_generation_handlers,
)
from app.features.admin_exercise_suggestions.api.routes import (
    router as admin_exercise_suggestions_router,
)
from app.api.endpoints.today_tasks import router as today_tasks_router
from app.api.endpoints.feedback_processing import router as feedback_router
from app.api.endpoints.document_upload import router as document_upload_router
from app.api.endpoints.constraints import router as constraints_router
from app.api.endpoints.plan_approval_retired import router as plan_approval_retired_router
from app.api.endpoints.scheduler import router as scheduler_router
from app.api.endpoints.notifications import router as notifications_router
from app.api.endpoints.alerts import router as alerts_router
from app.api.endpoints.inbox import router as inbox_router
from app.api.endpoints.eb_feed import router as eb_feed_router
from app.api.endpoints.patient_labs import router as patient_labs_router
from app.api.endpoints.doctor_workload import router as doctor_workload_router
from app.api.endpoints.doctor_analytics import router as doctor_analytics_router
from app.api.endpoints.gamification import router as gamification_router
from app.api.endpoints.teleconsult import router as teleconsult_router
from app.api.endpoints.caregivers import router as caregivers_router
from app.api.endpoints.outcomes import router as outcomes_router
from app.api.endpoints.patient_progress import router as patient_progress_router
from app.api.endpoints.patient_goals import router as patient_goals_router
from app.api.endpoints.treatment_burden_api import router as treatment_burden_router
from app.api.endpoints.teach_back_api import router as teach_back_router
from app.api.endpoints.terminology_api import router as terminology_router
from app.api.endpoints.evidence_registry_api import router as evidence_registry_router
from app.api.endpoints.care_transition_api import router as care_transition_router
from app.api.endpoints.device_api import router as device_router
from app.api.endpoints.billing_rules_api import router as billing_rules_router
from app.api.endpoints.exchange_api import router as exchange_router
from app.api.endpoints.mdt import router as mdt_router
from app.api.endpoints.certifications import router as certifications_router
from app.api.endpoints.audit import router as audit_router
from app.api.endpoints.doctor import router as doctor_dashboard_router
from app.api.endpoints.doctor_clinic_requests import router as doctor_clinic_requests_router
from app.api.endpoints.cross_clinic import router as cross_clinic_router
from app.api.endpoints.feature_flags import router as feature_flags_router
from app.api.endpoints.monitoring import router as monitoring_router
from app.api.endpoints.admin_registry import router as admin_registry_router
from app.api.endpoints.registry_video_review import router as registry_video_review_router
from app.api.endpoints.admin_cme import router as admin_cme_router

# 2026-06 monorepo merge — re-ported from NewMyRehab May branch (v995-v998)
from app.api.endpoints.admin_rewards import router as admin_rewards_router
from app.api.endpoints.internal_rewards import router as internal_rewards_router
from app.api.endpoints.mdt_coordination import router as mdt_coordination_router
from app.api.endpoints.admin_llm import router as admin_llm_router
from app.api.endpoints.doctor_profiles import router as doctor_profiles_router
from app.api.endpoints.fhir import router as fhir_router
from app.api.endpoints.sync import router as sync_router
from app.api.endpoints.gdpr import router as gdpr_router
from app.api.endpoints.samd_audit import router as samd_audit_router
from app.api.endpoints.adverse_events import router as adverse_events_router
from app.api.endpoints.patient_dashboard import router as patient_dashboard_router

# Patient App API (consolidated endpoints)
from app.api.endpoints.patient_home import router as patient_home_router
from app.api.endpoints.patient_plan_detail import router as patient_plan_detail_router
from app.api.endpoints.patient_exercises import router as patient_exercises_router
from app.api.endpoints.patient_progress_tracking import router as patient_progress_tracking_router
from app.api.endpoints.patient_notifications import router as patient_notifications_router
from app.api.endpoints.patient_settings import router as patient_settings_router
from app.api.endpoints.patient_family import router as patient_family_router
from app.api.endpoints.caregiver_scope import router as caregiver_scope_router
from app.api.endpoints.doctor_notifications import router as doctor_notifications_router
from app.api.endpoints.caregiver_notifications import router as caregiver_notifications_router
from app.api.endpoints.patient_symptoms import router as patient_symptoms_router
from app.api.endpoints.patient_education import router as patient_education_router
from app.api.endpoints.patient_education_news import router as patient_education_news_router
from app.api.endpoints.doctor_education import router as doctor_education_router
from app.api.endpoints.doctor_education_extra import router as doctor_education_extra_router
from app.api.endpoints.patient_education_review import router as patient_education_review_router
from app.api.endpoints.patient_documents import router as patient_documents_router
from app.api.endpoints.patient_emergency import router as patient_emergency_router

# patient_mdt router removed — MDT is a doctor-only collaboration surface;
# patients must not see MDT existed. Keep the import line out so any new
# patient-side MDT endpoint must be added explicitly (and reviewed).
from app.api.endpoints.patient_upcoming import router as patient_upcoming_router
# DISABLED (H-07 REVIEWED): Legacy exercise_registry_router has route collisions with exercises_router.
# exercises_router (from exercises.py) is the active replacement. Do NOT re-enable without merging routes.
# from app.api.endpoints.exercise_registry import router as exercise_registry_router

from app.services.background_scheduler import start_scheduler, stop_scheduler
from app.core.secure_logging import setup_secure_logging
from app.core.cors import CLINICAL_EXPOSED_HEADERS, cors_policy
from app.core.rate_limit import limiter
from app.core.rate_middleware import (
    RateLimitMiddleware,
    BurstProtectionMiddleware,
    get_rate_limiter_mode,
    rate_limiter_condition,
)
from app.middleware.body_size_limit import BodySizeLimitMiddleware

from app.core.exception_handler import GlobalExceptionMiddleware, register_exception_handlers


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("[START] UzCure API v6.1.0 starting up...")

    # HIPAA Security Validation
    try:
        from app.core.config import settings
        from app.core.encryption import get_encryptor

        # Validate encryption key
        if settings.is_production and not settings.ENCRYPTION_KEY_V1:
            logger.error("[CRITICAL] ENCRYPTION_KEY_V1 not set in production - HIPAA violation!")
            raise RuntimeError("ENCRYPTION_KEY_V1 required in production for PHI encryption")

        # Log key rotation mode
        if settings.ENCRYPTION_KEY_V2:
            logger.info(
                "[OK] Key rotation mode active — V2 primary (new writes), V1 fallback (existing data). "
                "Run scripts/rotate_phi_encryption.py to migrate all rows to V2."
            )
        else:
            logger.info("[OK] Single key mode (V1) — set ENCRYPTION_KEY_V2 to enable rotation")

        # Test encryption/decryption with current key configuration
        encryptor = get_encryptor()
        test_val = "test_phi_data"
        encrypted = encryptor.encrypt(test_val)
        decrypted = encryptor.decrypt(encrypted)
        if decrypted != test_val:
            raise RuntimeError("Encryption test failed - decrypted value doesn't match")
        logger.info("[OK] PHI encryption validated")

        # Validate database SSL in production
        if settings.is_production and "postgresql" in settings.DATABASE_URL.lower():
            db_sslmode = os.environ.get("DB_SSLMODE", "require")
            if db_sslmode not in ("require", "verify-ca", "verify-full"):
                logger.warning(
                    "[WARNING] DB_SSLMODE=%s is not recommended for production. "
                    "Use 'require', 'verify-ca', or 'verify-full' for HIPAA compliance.",
                    db_sslmode,
                )
            else:
                logger.info("[OK] Database SSL enforced (sslmode=%s)", db_sslmode)


    except Exception as e:
        logger.error(f"[ERROR] Security validation failed: {e}")
        if settings.is_production:
            raise  # Fail fast in production

    setup_secure_logging()
    try:
        start_scheduler()
        logger.info("[OK] Background scheduler started")
    except Exception as e:
        logger.error(f"[ERROR] Failed to start scheduler: {e}")
    # NOTE: output_language column managed by Alembic (already deployed)

    # -- B02+BUG9 FIX: Preload exercise registry cache from DB at startup --
    try:
        from app.db.database import SessionLocal
        from app.services import (
            db_exercise_registry as _db_reg,
        )  # FIX-RC7: import module, not variable

        _startup_db = SessionLocal()
        try:
            _db_reg.refresh_cache(_startup_db)
            # FIX-RC7: Use module-level reference (updated by refresh_cache), not stale local import
            logger.info(
                "[OK] Exercise registry DB cache preloaded: %d exercises",
                len(_db_reg._exercise_cache),
            )
        finally:
            _startup_db.close()
    except Exception as e:
        logger.warning(
            "[WARN] Registry DB cache preload failed (will use hardcoded fallback): %s", e
        )

    # Exact legacy advice retirement runs once in coordinated bootstrap,
    # before request workers and schedulers start; never independently per worker.

    # NO RECOVERY AT BOOT. Jobs a previous process left `running` are adopted by
    # the dispatcher's sweep (worker._sweep_loop), only once this process has
    # seen the database reachable for a staleness window, which a fresh process
    # never has: after an outage past 180 s every live heartbeat is stale until
    # its next beat, and a process booting in that gap re-queued live jobs. The
    # boot branch that waited for that window could never run (review M8).
    #
    # START THE DISPATCHER UNCONDITIONALLY, so this process has a watchdog. A
    # boot recovery that raised (no connection slots at boot) used to skip this
    # line, leaving the process with no dispatcher and no sweep until a
    # submission happened to land on it (review F8).
    #
    # `start_job_dispatcher()` had exactly one caller: `schedule_job`. So a
    # worker that had never received a submission never started a dispatcher
    # -- and the periodic stuck-job sweep runs inside the dispatcher loop.
    # On a clean deploy, recovery finds no orphans, nothing is scheduled, and
    # every gunicorn worker boots with NO watchdog at all.
    #
    # A `running` row whose owner died was then reachable only by the
    # read-path reaper, which fired solely when the owning doctor polled
    # that one job. A doctor who navigated away left the job swept by
    # nothing until the next deploy. That reaper is gone (P2-T8), so this
    # sweep is now the only recovery path and must run in every process.
    #
    # The dispatcher is idempotent and cheap when idle: it polls, finds
    # nothing, and sweeps on its own 60s clock.
    try:
        from app.features.plan_generation.jobs.worker import start_job_dispatcher

        start_job_dispatcher()
        logger.info("[OK] Plan job dispatcher started (watchdog armed)")
    except Exception as _disp_exc:  # noqa: BLE001 - never block boot on this
        logger.error("[ERROR] Could not start plan job dispatcher: %s", _disp_exc)

    # BUG-18 FIX: Removed runtime ALTER TABLE (was BUG-7 one-time migration).
    # This DDL is now permanently applied in production. Runtime schema mutation
    # at startup is an anti-pattern that conflicts with Alembic-managed migrations.
    # If you need this on a fresh DB, add it as an Alembic migration instead.
    logger.info("[OK] BUG-7 exercise_id columns: runtime ALTER TABLE removed (now permanent)")

    # -- LLM PREFLIGHT: fail fast on a misconfigured generation model/key --------
    # ROOT-CAUSE GUARD: a well-formed but non-existent model (e.g. the
    # `claude-sonnet-4-8` typo that took generation down) or a bad/revoked key is
    # otherwise accepted at config load and only fails when a doctor triggers a
    # real plan. Here we make a 1-token call against the CONFIGURED model at
    # startup. A DETERMINISTIC error (bad model / bad key) fails the boot in
    # production, so Azure keeps the last-good container and the broken deploy
    # never serves traffic. TRANSIENT upstream errors (overload/timeout/network)
    # log a warning but never block boot.
    # Gate: run ONLY in a real production deploy (the audit's intent — a bad
    # deploy fails fast) and NEVER under pytest (tests build the app and must
    # not make a real API call, be taken down by a placeholder key, or by a
    # SQLite schema without llm_provider_configs). A provider-BUILD failure
    # (e.g. transient DB error) is classified transient by run_llm_preflight and
    # never blocks boot — only a bad model/key (deterministic) does.
    import sys as _sys

    app.state.llm_preflight = {"ok": None, "error_type": "not_run", "message": "preflight not run"}
    try:
        from app.features.plan_generation.infrastructure.llm_factory import run_llm_preflight
        from app.features.plan_generation.settings import get_plan_v2_settings

        _v2 = get_plan_v2_settings()
        _under_pytest = "pytest" in _sys.modules
        if not _v2.PLAN_V2_STARTUP_PREFLIGHT:
            app.state.llm_preflight = {
                "ok": None,
                "error_type": "disabled",
                "message": "PLAN_V2_STARTUP_PREFLIGHT=false",
            }
            logger.warning(
                "[WARN] LLM startup preflight DISABLED (PLAN_V2_STARTUP_PREFLIGHT=false)"
            )
        elif _under_pytest or not _real_deployment():
            # Staging is a real deployment with real provider keys and is the
            # place a candidate is proven before the swap; skipping the gate
            # there (measured live 2026-09-03: "preflight runs in production
            # only" on the staging slot) meant the row sweep and the boot gate
            # were never exercised before production.
            app.state.llm_preflight = {
                "ok": None,
                "error_type": "skipped",
                "message": "preflight runs on production and staging only",
            }
            logger.info("[OK] LLM preflight skipped (local / test run)")
        else:
            _pf = await run_llm_preflight(float(_v2.PLAN_V2_PREFLIGHT_TIMEOUT_SECONDS))
            app.state.llm_preflight = _pf
            # Row-level sweep: every enabled provider row is validated on its
            # own, and a row that fails DETERMINISTICALLY is excluded from the
            # chain until the next sweep (audit G, D1). The chain preflight
            # above stops at the first healthy leg and cannot see dead backups.
            try:
                from app.features.plan_generation.infrastructure.llm_factory import (
                    preflight_enabled_rows,
                )

                app.state.llm_row_preflight = await preflight_enabled_rows(
                    float(_v2.PLAN_V2_PREFLIGHT_TIMEOUT_SECONDS)
                )
            except Exception as _row_exc:  # noqa: BLE001 — never boot-blocking
                logger.warning("llm_row_preflight_sweep_failed reason=%s", _row_exc)
            if _pf.get("ok") and _pf.get("degraded"):
                # A chain with a dead primary but a healthy backup CAN serve, so
                # it must boot. Blocking here took production down on 2026-07-22:
                # an anthropic->openai chain was built with OpenAI healthy, and
                # the app refused to start because the primary's billing balance
                # was empty — taking authentication and patient records with it.
                # Loud, but never fatal: the platform stays up, plan generation
                # is marked degraded, and /health reports which leg is serving.
                logger.error(
                    "[DEGRADED] LLM preflight passed on a BACKUP leg — plan generation is "
                    "degraded but the platform is serving. model=%s msg=%s failed_legs=%s",
                    _pf.get("model"),
                    _pf.get("message"),
                    _pf.get("degraded_from"),
                )
            elif _pf.get("ok"):
                logger.info(
                    "[OK] LLM preflight passed: model=%s latency=%sms",
                    _pf.get("model"),
                    _pf.get("latency_ms"),
                )
            elif _pf.get("transient"):
                logger.warning(
                    "[WARN] LLM preflight transient failure (NOT blocking boot): "
                    "model=%s error=%s msg=%s",
                    _pf.get("model"),
                    _pf.get("error_type"),
                    _pf.get("message"),
                )
            else:
                logger.error(
                    "[CRITICAL] LLM preflight FAILED — plan generation is misconfigured. "
                    "model=%s error=%s msg=%s. Fix PLAN_V2_MODEL / ANTHROPIC_API_KEY.",
                    _pf.get("model"),
                    _pf.get("error_type"),
                    _pf.get("message"),
                )
                raise RuntimeError(
                    f"LLM preflight failed (model={_pf.get('model')}, "
                    f"error={_pf.get('error_type')}): {_pf.get('message')}. "
                    "Deployment blocked — correct the model/key env and redeploy."
                )
    except RuntimeError:
        raise  # deterministic config failure in production — fail the boot
    except Exception as e:  # noqa: BLE001 — preflight infra error must not crash a healthy app
        logger.warning("[WARN] LLM preflight could not run (non-blocking): %s", e)

    # Let Gunicorn/Uvicorn own SIGTERM handling. Lifespan teardown below performs
    # graceful cleanup when the server initiates shutdown.
    logger.info("[OK] Using server-managed SIGTERM handling")

    yield

    # =====================================================================
    # GRACEFUL SHUTDOWN SEQUENCE (INFRA-002)
    # Each step is wrapped in try/except so one failure does not block the
    # remaining cleanup steps. The entire sequence is capped at 30 seconds.
    # =====================================================================
    async def _shutdown_sequence() -> None:
        logger.info("[STOP] Starting graceful shutdown...")

        # 0. Stop claiming plan jobs ------------------------------------------
        # First, so the dispatcher cannot claim a queued job while step 4
        # cancels and releases the in-flight ones.
        try:
            from app.features.plan_generation.jobs.worker import stop_job_dispatcher

            await stop_job_dispatcher()
            logger.info("[OK] Plan job dispatcher stopped")
        except Exception as exc:
            logger.error("[ERROR] Plan job dispatcher stop failed: %s", exc)

        # 1. Close all WebSocket connections -----------------------------------
        try:
            from app.api.endpoints.messages import manager as ws_manager

            closed = await ws_manager.close_all()
            logger.info("[OK] Closed %d WebSocket connection(s)", closed)
        except Exception as exc:
            logger.error("[ERROR] WebSocket cleanup failed: %s", exc)

        # 2. Stop APScheduler (existing logic) ---------------------------------
        try:
            stop_scheduler()
            logger.info("[OK] Background scheduler stopped")
        except Exception as exc:
            logger.error("[ERROR] Scheduler shutdown failed: %s", exc)

        # 3. Close Redis connections (rate limiter manager) --------------------
        try:
            from app.core.rate_middleware import _manager as rl_manager

            redis_limiter = rl_manager._redis_limiter
            if redis_limiter is not None and redis_limiter._client is not None:
                redis_limiter._client.close()
                redis_limiter._client = None
                logger.info("[OK] Redis rate-limiter connection closed")
            else:
                logger.info("[OK] No active Redis rate-limiter connection to close")
        except Exception as exc:
            logger.error("[ERROR] Redis cleanup failed: %s", exc)

        # 4. Release in-flight plan jobs BEFORE the DB engine goes away --------
        # Ordering is load-bearing: the release is a DB write, so it must happen
        # while the pool is still alive. Previously this step did not exist at all
        # and step 5 disposed the engine out from under a running generation,
        # which then died holding a 'running' row that the next boot tombstoned.
        try:
            from app.features.plan_generation.jobs.identity import get_worker_id
            from app.features.plan_generation.jobs.recovery import (
                release_jobs_for_shutdown,
            )
            from app.features.plan_generation.jobs.worker import (
                _INFLIGHT_TASKS,
                inflight_job_count,
            )

            pending = inflight_job_count()
            if pending:
                logger.info("[STOP] Draining %d in-flight plan job(s)...", pending)
                for _task in list(_INFLIGHT_TASKS):
                    _task.cancel()
                # Bounded: the outer _shutdown_sequence has a 30s budget and the
                # container will be SIGKILLed regardless. Whatever does not settle
                # is still released on the row below, so nothing is lost either way.
                await asyncio.gather(*list(_INFLIGHT_TASKS), return_exceptions=True)

            _rel_db = SessionLocal()
            try:
                released = release_jobs_for_shutdown(_rel_db, worker_id=get_worker_id())
                logger.info("[OK] Released %d in-flight plan job(s) for the next process", released)
            finally:
                _rel_db.close()
        except Exception as exc:
            logger.error("[ERROR] Plan job release failed: %s", exc)

        # 5. Dispose DB engine (drain connection pool) -------------------------
        try:
            from app.db.database import engine as db_engine

            db_engine.dispose()
            logger.info("[OK] Database connection pool disposed")
        except Exception as exc:
            logger.error("[ERROR] Database pool disposal failed: %s", exc)

        logger.info("[STOP] Graceful shutdown complete")

    try:
        await asyncio.wait_for(_shutdown_sequence(), timeout=30.0)
    except asyncio.TimeoutError:
        logger.error("[STOP] Graceful shutdown timed out after 30 seconds - forcing exit")


# API docs disclosure gate. The OpenAPI schema + interactive docs map every
# endpoint, parameter, and request/response model — including admin/internal/cron
# routes. On a clinical PHI API that is an unnecessary attacker aid (OWASP API8
# Security Misconfiguration / API9 Improper Inventory Management), so the schema
# (`/openapi.json`), ReDoc (`/redoc`), and the custom Swagger UI (`/docs`) are
# served only by a declared local/test process (S1, app.core.deployment_class).
_is_production = _real_deployment()


def _api_docs_enabled() -> bool:
    """Docs are OFF unless this process is provably local/test or explicitly opted in.

    Root (external audit 2026-10-10): the gate was `not production`, and staging
    runs ENVIRONMENT=development, so api-staging served /docs, /redoc and the
    full /openapi.json (678 paths incl. /api/scheduler/cron/*) anonymously.
    Invariant: a real deployment (DEPLOYMENT_CLASS staging/production, or none
    declared) NEVER serves docs, even with the opt-in; a declared local/test process
    does. No ENVIRONMENT label decides (S1).
    """
    return not _real_deployment()


_docs_enabled = _api_docs_enabled()

# Initialize the sanitized provider before configuring the application boundary.
# none mode leaves structured logs and durable local correlation active.
from app.core.telemetry import init_telemetry as _init_telemetry

_init_telemetry()

from app.core.website_application import CorrelatedFastAPI

app = CorrelatedFastAPI(
    title="UzCure API",
    version="6.2.0",
    description="""
## UzCure Rehabilitation API

UzCure supports clinician-reviewed rehabilitation plans and patient follow-up.

### Rehabilitation generation
- Three logical model stages: patient assessment, plan authoring and independent verification.
- Physical provider requests, including bounded retries and corrections, are recorded separately.
- Internal exercise registry retrieval precedes evidence retrieval and plan authoring.
- Registry-owned instructions and media retain their canonical exercise identity.
- Plans support English, Russian, Uzbek Latin and Uzbek Cyrillic.
- Generated plans are drafts; patient delivery requires clinician approval of the exact revision.

### Access and operation
Protected clinical routes enforce authentication, role permissions and clinic scope.
Token lifetimes, rate limits, provider selection and generation budgets depend on the
running configuration; endpoint responses and generation records report their outcomes.
""",
    contact={
        "name": "UzCure Engineering",
        "url": "https://uzcure.com",
        "email": "dev@uzcure.com",
    },
    license_info={
        "name": "Proprietary",
    },
    lifespan=lifespan,
    docs_url=None,
    redoc_url="/redoc" if _docs_enabled else None,
    openapi_url="/openapi.json" if _docs_enabled else None,
    swagger_ui_oauth2_redirect_url="/docs/oauth2-redirect",
    redirect_slashes=False,  # FIX: Prevent HTTP redirect on trailing slash (breaks CORS preflight)
)
from app.core.telemetry import instrument_application as _instrument_application
_instrument_application(app)

# W-11: this service's clients are browsers holding the session in HttpOnly cookies, so no
# sign-in, registration or refresh answer repeats a bearer token in its JSON body
# (app/api/endpoints/auth.py _session_body_for_this_service). The mobile service is a
# separate application (app/bootstrap/mobile_app.py) that does not set this.
app.state.cookie_session_only = True

_DOCS_STATIC_DIR = Path(__file__).resolve().parent / "static" / "swagger"
_DOCS_STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount(
    "/docs-static",
    StaticFiles(directory=str(_DOCS_STATIC_DIR), check_dir=False),
    name="docs-static",
)


def _swagger_asset_urls() -> tuple[str, str, str]:
    """Prefer local Swagger UI assets; fall back to CDN if files are unavailable."""
    js_local = _DOCS_STATIC_DIR / "swagger-ui-bundle.js"
    css_local = _DOCS_STATIC_DIR / "swagger-ui.css"
    icon_local = _DOCS_STATIC_DIR / "favicon-32x32.png"

    if js_local.exists() and css_local.exists() and icon_local.exists():
        return (
            "/docs-static/swagger-ui-bundle.js",
            "/docs-static/swagger-ui.css",
            "/docs-static/favicon-32x32.png",
        )

    return (
        "https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui-bundle.js",
        "https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui.css",
        "https://fastapi.tiangolo.com/img/favicon.png",
    )


if _docs_enabled:

    @app.get("/docs", include_in_schema=False)
    async def custom_swagger_ui_html():
        swagger_js_url, swagger_css_url, swagger_favicon_url = _swagger_asset_urls()
        return get_swagger_ui_html(
            openapi_url=app.openapi_url,
            title=f"{app.title} - Swagger UI",
            oauth2_redirect_url=app.swagger_ui_oauth2_redirect_url,
            swagger_js_url=swagger_js_url,
            swagger_css_url=swagger_css_url,
            swagger_favicon_url=swagger_favicon_url,
        )

    @app.get(app.swagger_ui_oauth2_redirect_url, include_in_schema=False)
    async def swagger_ui_redirect():
        return get_swagger_ui_oauth2_redirect_html()


# === MIDDLEWARE (order matters!) ===
# 1. Burst protection (blocks DDoS)
# P2-8 FIX: Disabled — get_clinic_id/require_clinic_id have zero callers
# Re-enable when clinic-scoped endpoints consume tenant context
# app.add_middleware(TenantMiddleware)
app.add_middleware(BurstProtectionMiddleware, requests_per_second=20)

# Global body-size cap (reject oversized bodies before they are buffered).
# JSON/other capped tight; multipart/form-data gets headroom for the 50 MB
# document-upload path (which still enforces its own per-file/total limits).
# Env-overridable: MAX_REQUEST_BODY_BYTES, MAX_UPLOAD_BODY_BYTES.
app.add_middleware(BodySizeLimitMiddleware)

# 0. Global exception handler (catches unhandled errors - C-09)
# M-02 FIX: Force debug=False in production regardless of env var
_debug_mode = os.getenv("DEBUG", "false").lower() == "true"
if _debug_mode and _real_deployment():
    logging.warning("DEBUG=true in production environment - forcing debug=False for security")
    _debug_mode = False
app.add_middleware(GlobalExceptionMiddleware, debug=_debug_mode)

# 2. Global rate limiting
app.add_middleware(RateLimitMiddleware, requests_per_minute=100)

# 3. CORS
# One policy for the web and mobile APIs (app/core/cors.py::cors_policy):
# loopback origins are granted only to a declared local/test process (S1); a
# deployed API allows uzcure.com plus the exact CORS_ORIGINS, and an operator
# CORS_ALLOW_ORIGIN_REGEX may only ADD non-loopback origins.
CORS_ORIGINS, CORS_ALLOW_ORIGIN_REGEX = cors_policy(
    None,
    os.getenv("CORS_ORIGINS"),
    os.getenv("CORS_ALLOW_ORIGIN_REGEX"),
)
if not CORS_ORIGINS and _real_deployment():
    logging.warning("CORS_ORIGINS not set in production - only uzcure.com origins are allowed")
from app.middleware.security_headers import SecurityHeadersMiddleware

app.add_middleware(SecurityHeadersMiddleware)

# CSRF double-submit protection. Opt-out via MYREHAB_CSRF_ENABLED=false
# for environments that aren't ready for the migration. CORS is added last
# below because Starlette's last-added middleware is outermost; otherwise a
# CSRF rejection returns before CORS can make its structured 403 visible to the
# browser.
if os.getenv("MYREHAB_CSRF_ENABLED", "true").lower() != "false":
    from app.middleware.csrf import CsrfMiddleware

    app.add_middleware(CsrfMiddleware)

# One-click reviewer sessions may inspect dashboards but can never mutate data.
from app.middleware.workspace_read_only import WorkspaceReadOnlyMiddleware

app.add_middleware(WorkspaceReadOnlyMiddleware)

# Keep CORS outside every rejecting middleware. Earlier middleware can short-circuit a request
# (CSRF, read-only workspace, rate/body limits, global exception handling), and
# an allowed browser origin must still be able to read that response. Adding
# this after those handlers is the Starlette ordering contract that guarantees it.
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_origin_regex=CORS_ALLOW_ORIGIN_REGEX,
    allow_credentials=True,
    # Keep origins restricted, but avoid preflight failures from new/custom headers/methods.
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=CLINICAL_EXPOSED_HEADERS,
    max_age=7200,
)

# Slowapi rate limit handler
app.state.limiter = limiter
# A doctor without a chosen specialty is held (428 SPECIALTY_REQUIRED) on the web API.
app.state.enforce_doctor_specialty = True

# API-001: Unified exception handlers for consistent error format
# Replaces individual handlers (including slowapi's default)
register_exception_handlers(app)

app.include_router(auth_router, prefix="/api/auth", tags=["Auth"])
app.include_router(cross_clinic_router, prefix="/api/cross-clinic", tags=["Cross-Clinic"])
# patient_progress_router owns the STATIC /api/patients/stats (+ "", complete-day,
# miss-day). It MUST be registered before patients_router, whose GET /{patient_id}
# would otherwise match "stats" and 422 on int-parsing (FastAPI matches routes in
# registration order and does not fall through a path-converter mismatch).
app.include_router(patient_progress_router, prefix="/api/patients", tags=["Patient App"])
app.include_router(patients_router, prefix="/api/patients")
app.include_router(plans_router, prefix="/api/plans", tags=["Doctor Plans"])
app.include_router(
    plan_save_router,
    prefix="/api/plans",
    tags=["Doctor Plans"],
)
app.include_router(plan_delivery_router, prefix="/api/plans", tags=["Doctor Plans"])
app.include_router(nurse_visits_router, prefix="/api/nurse-visits", tags=["Nurse Visits"])
# Public, unauthenticated client configuration (PWA kill switch). No PHI, no
# version/commit detail (L-01). Deliberately reachable without a token so the
# switch works even for a client that cannot authenticate.
app.include_router(public_client_config_router, prefix="/api/public", tags=["Public Client Config"])
app.include_router(public_landing_data_router, prefix="/api/public", tags=["Public Landing"])
app.include_router(patient_vitals_router, prefix="/api/patient-vitals", tags=["Patient App"])
app.include_router(
    patient_medications_router, prefix="/api/patient-medications", tags=["Patient App"]
)
app.include_router(patient_allergies_router, prefix="/api/patient-allergies", tags=["Patient App"])
app.include_router(nurse_router, prefix="/api/nurse", tags=["Nurse"])
app.include_router(territory_router, prefix="/api/territory", tags=["Territorial continuity"])
app.include_router(
    plan_exercises_router,
    prefix="/api/plan-exercises",
    tags=["Doctor Plans"],
)
app.include_router(tasks_router, prefix="/api/tasks", tags=["Daily Tasks"])
app.include_router(sessions_router, prefix="/api/sessions", tags=["Sessions"])
# Lifecycle (start/pause/resume/stop) for an IN-PROGRESS session. Separate prefix
# from /api/sessions on purpose: that router owns task completion, this one owns
# the lifecycle record, and merging them would let one silently half-do the
# other's job.
app.include_router(rehab_sessions_router, prefix="/api/rehab-sessions", tags=["Rehab Sessions"])
app.include_router(exercises_router, prefix="/api/exercises", tags=["Exercises"])
app.include_router(doctor_patient_router, prefix="/api/doctor-patient", tags=["Doctor-Patient"])
app.include_router(triage_router, prefix="/api/triage", tags=["Triage"])
app.include_router(admin_router, prefix="/api/admin", tags=["Admin"])
app.include_router(invites_router, prefix="/api/invites", tags=["Patient Invites"])
app.include_router(messages_router, prefix="/api/messages", tags=["Messaging"])
app.include_router(support_router, prefix="/api/support", tags=["AI Support"])
app.include_router(checkin_router, prefix="/api/checkin", tags=["Daily Check-In"])
app.include_router(actions_router, prefix="/api/actions", tags=["Doctor Actions"])
app.include_router(baseline_router, prefix="/api/baseline", tags=["Baseline Assessment"])
app.include_router(constraints_router, prefix="/api/constraints", tags=["Clinical Constraints"])
# S4: the legacy RehabPlan approval lifecycle is retired on the web API (410);
# /api/plans/jobs/{job_id}/approve is the one approval authority.
app.include_router(
    plan_approval_retired_router,
    prefix="/api/plan-approval",
    tags=["Doctor Plans"],
)
app.include_router(
    plan_generation_router,
    prefix="/api/plans",
    tags=["Doctor Plans"],
)
app.include_router(
    admin_exercise_suggestions_router,
    prefix="/api/admin/exercise-suggestions",
    tags=["Admin Exercise Suggestions"],
)
register_plan_generation_handlers(app)
app.include_router(today_tasks_router, prefix="/api/plans", tags=["Today Tasks"])
app.include_router(feedback_router, prefix="/api/plans", tags=["Patient Feedback"])
app.include_router(
    document_upload_router,
    prefix="/api/plans",
    tags=["Doctor Plans"],
)
app.include_router(progression_router, prefix="/api/progression", tags=["Phase Progression"])
app.include_router(scheduler_router, prefix="/api/scheduler", tags=["Task Scheduler"])
app.include_router(notifications_router, prefix="/api/notifications", tags=["Notifications"])
app.include_router(alerts_router, prefix="/api", tags=["Alerts"])
app.include_router(inbox_router, prefix="/api", tags=["Inbox"])
app.include_router(eb_feed_router, prefix="/api/eb-feed", tags=["Evidence-Based Feed"])
app.include_router(patient_labs_router, prefix="/api/patient-labs", tags=["Patient App"])
app.include_router(doctor_workload_router, prefix="/api/doctor-workload", tags=["Doctor Workload"])
app.include_router(doctor_analytics_router, prefix="/api/doctor-analytics", tags=["Doctor"])
app.include_router(gamification_router, prefix="/api/gamification", tags=["Gamification"])
app.include_router(teleconsult_router, prefix="/api/teleconsult", tags=["Teleconsultation"])
app.include_router(caregivers_router, prefix="/api/caregivers", tags=["Caregivers"])
app.include_router(outcomes_router, prefix="/api/outcomes", tags=["Outcome Tracking"])
app.include_router(doctor_dashboard_router, prefix="/api/doctor", tags=["Doctor"])
app.include_router(
    doctor_clinic_requests_router, prefix="/api/doctors", tags=["Doctor Clinic Requests"]
)
app.include_router(feature_flags_router, prefix="/api/feature-flags", tags=["Feature Flags"])
app.include_router(monitoring_router, prefix="/api/monitoring", tags=["Monitoring"])
app.include_router(doctor_profiles_router, prefix="/api/doctors", tags=["Doctor Profiles"])

app.include_router(admin_registry_router, prefix="/api/admin/registry", tags=["Admin"])
# Registry video content review: a verified Doctor's clinical attestation that a
# registry video demonstrates its exercise. Doctor-only, so not under /api/admin
# (system administration is not clinical access). Web API only; the mobile API
# (app/bootstrap/mobile_app.py) does not mount it.
app.include_router(
    registry_video_review_router,
    prefix="/api/registry/video-reviews",
    tags=["Registry Video Review"],
)
app.include_router(admin_cme_router, prefix="/api/admin/cme", tags=["Admin"])
# 2026-06 monorepo merge — re-ported features (alembic v995-v998).
# Rewards: admin-guarded inside the routers themselves (require_admin).
app.include_router(admin_rewards_router, prefix="/api/admin", tags=["Admin Rewards"])
app.include_router(internal_rewards_router, prefix="/api/internal", tags=["Internal Rewards"])
# MDT case conferences: doctor-only collaboration surface. The system admin is
# not in either MDT role list: case packets, patient records, chat and decisions
# are clinical content (app/api/deps/patient_access.py states the rule).
# MDT case conferences: doctor-only collaboration surface — same router-level
# role guard as mdt_router below; patients must never see MDT existed.
from app.api.deps import require_roles as _require_roles  # local import for router-level dep

app.include_router(
    mdt_coordination_router,
    prefix="/api/mdt",
    tags=["MDT Coordination"],
    dependencies=[Depends(_require_roles(["doctor", "clinic_admin", "nurse"]))],
)
app.include_router(admin_llm_router, prefix="/api/admin/llm/providers", tags=["Admin LLM"])
app.include_router(fhir_router, prefix="/api/fhir", tags=["FHIR R4"])
app.include_router(sync_router, prefix="/api/sync", tags=["Offline Sync"])
app.include_router(gdpr_router, prefix="/api/gdpr", tags=["GDPR"])
app.include_router(samd_audit_router, prefix="/api/audit/samd", tags=["SaMD Audit"])
app.include_router(patient_goals_router, prefix="/api/patients", tags=["Patient App"])
# v7 section 27: the total daily load a patient carries, surfaced to the
# clinician who reviews their plan. Same /api/patients prefix as the other
# patient-scoped doctor surfaces.
app.include_router(treatment_burden_router, prefix="/api/patients", tags=["Doctor Plans"])
# v7 section 27: one comprehension check on a high-impact instruction.
app.include_router(teach_back_router, prefix="/api", tags=["Patient App"])
# v7 section 26B: terminology as a platform capability, not codes scattered
# across tables. FHIR operation names at the boundary (section 26A).
app.include_router(terminology_router, prefix="/api", tags=["Terminology"])
# v7 sections 9, 25A and 28: the specialty evidence registry. The tables
# existed since v1062 with no producer or consumer; these routes are what
# make curation possible and make generated content traceable to what
# supported it.
app.include_router(evidence_registry_router, prefix="/api", tags=["Evidence Registry"])
# v7 sections 27 and 76: the structured handover. Both sides of a care
# transition can read it -- the receiving practice usually has no prior
# relationship with the patient, so requiring one would make the packet
# unopenable by its own recipient.
app.include_router(care_transition_router, prefix="/api", tags=["Care Transitions"])
# v7 section 26D: remote device lifecycle. The point of these routes is
# /explain-gap -- a missing reading must be explainable by the equipment
# before it is attributed to the patient.
app.include_router(device_router, prefix="/api", tags=["Remote Devices"])
# v7 section 22: commercial policy as effective-dated data rather than a
# constant in clinical code. Platform-admin only -- this table has no
# row-level security, because the platform-wide rule every clinic resolves
# against has clinic_id NULL and a tenancy filter would hide it from all of
# them, so the role check is what protects it.
app.include_router(billing_rules_router, prefix="/api", tags=["Billing Rules"])
# v7 sections 18 and 76: governed cross-hospital exchange. There is
# deliberately no route here that returns another hospital's clinical data
# -- that read goes through cross_clinic_read after assert_may_disclose and
# record_access, and a second path to the same data would be a second
# chance to forget one of them.
app.include_router(exchange_router, prefix="/api", tags=["Cross-Hospital Exchange"])
# S9: surfaces that decided clinical questions from hardcoded rules (DPI risk score, pose and
# exercise-monitoring angle/pain limits, expected recovery trajectories, the MPIB test harness)
# answer 410; app/api/endpoints/retired_clinical_rules.py names each.
from app.api.endpoints.retired_clinical_rules import RETIRED_SURFACES

for _retired_prefix, _retired_router in RETIRED_SURFACES:
    app.include_router(_retired_router, prefix=_retired_prefix, tags=["Retired"])

# MDT is doctor/admin only. Apply role guard at the router level so every
# endpoint inherits the check — including any future additions that forget
# their per-handler patient guard.
app.include_router(
    mdt_router,
    prefix="/api/mdt",
    tags=["MDT Collaboration"],
    dependencies=[Depends(_require_roles(["doctor", "clinic_admin", "nurse"]))],
)
# WS endpoint mounted directly on app so the router-level HTTPBearer dep
# does not run (HTTPBearer requires a Request, not a WebSocket). The WS
# handler validates its own JWT via the token query param.
from app.api.endpoints.mdt import mdt_chat_websocket as _mdt_ws_handler

app.add_api_websocket_route("/api/mdt/ws", _mdt_ws_handler)
app.include_router(certifications_router, prefix="/api/certifications", tags=["Certifications"])
app.include_router(audit_router, prefix="/api/audit", tags=["FDA Audit Trail"])
app.include_router(adverse_events_router, prefix="/api/adverse-events", tags=["Adverse Events"])
app.include_router(patient_dashboard_router, prefix="/api/dashboard", tags=["Patient App"])
app.include_router(patient_home_router, prefix="/api", tags=["Patient App"])
app.include_router(patient_plan_detail_router, prefix="/api", tags=["Patient App"])
app.include_router(patient_exercises_router, prefix="/api", tags=["Patient App"])
app.include_router(patient_progress_tracking_router, prefix="/api", tags=["Patient App"])
app.include_router(patient_notifications_router, prefix="/api", tags=["Patient App"])
app.include_router(patient_settings_router, prefix="/api", tags=["Patient App"])
app.include_router(patient_family_router, prefix="/api", tags=["Patient App"])
app.include_router(caregiver_scope_router, prefix="/api", tags=["Caregiver App"])
app.include_router(doctor_notifications_router, prefix="/api", tags=["Doctor App"])
app.include_router(caregiver_notifications_router, prefix="/api", tags=["Caregiver App"])
app.include_router(patient_symptoms_router, prefix="/api", tags=["Patient App"])
app.include_router(patient_education_router, prefix="/api", tags=["Patient App"])
app.include_router(patient_education_news_router, prefix="/api", tags=["Patient App"])
app.include_router(doctor_education_router, prefix="/api", tags=["Doctor"])
app.include_router(doctor_education_extra_router, prefix="/api", tags=["Doctor"])
# The website only: the patient-education review is a web composer workflow. Nesting it in
# doctor_education_router put it on every mount of that router, the mobile API included,
# past the reviewed mobile contract (tests/api/test_mobile_route_contract.py).
app.include_router(patient_education_review_router, prefix="/api/doctor/education", tags=["Doctor"])
app.include_router(patient_documents_router, prefix="/api", tags=["Patient App"])
app.include_router(patient_emergency_router, prefix="/api/patient", tags=["Patient App"])
app.include_router(patient_upcoming_router, prefix="/api", tags=["Patient App"])


from app.api.endpoints.evidence_audit import router as evidence_audit_router
from app.api.endpoints.service_hub import router as service_hub_router
from app.api.endpoints.prompt_admin import router as prompt_admin_router

from app.api.endpoints.clinics import router as clinics_router

app.include_router(clinics_router, prefix="/api/admin/clinics", tags=["Admin"])
app.include_router(evidence_audit_router, prefix="/api/admin", tags=["Admin"])
app.include_router(service_hub_router, prefix="/api/services", tags=["Service Hub"])
app.include_router(prompt_admin_router, prefix="/api/admin", tags=["Admin"])

# v6.1 Evidence-Based Architecture endpoints
from app.api.endpoints.evidence_ledger_api import router as evidence_ledger_router
from app.api.endpoints.retraction_api import router as retraction_router
# 2026-04-22: safe_fallbacks endpoint removed — its canned per-condition
# "safe fallback library" violated the per-patient architecture directive.
# from app.api.endpoints.safe_fallbacks import router as safe_fallbacks_router

app.include_router(
    evidence_ledger_router, prefix="/api/evidence-ledger", tags=["Evidence Ledger v6.1"]
)
# 2026-04-22: app.include_router(safe_fallbacks_router, ...)  # removed
app.include_router(retraction_router, prefix="/api/retraction", tags=["Retraction Watchdog v6.1"])

from app.api.endpoints.admin_vector_search import router as admin_vector_search_router
from app.api.endpoints.admin_evidence_cache import router as admin_evidence_cache_router

app.include_router(admin_vector_search_router, prefix="/api/admin/vector-search", tags=["Admin"])
app.include_router(admin_evidence_cache_router, prefix="/api/admin/evidence-cache", tags=["Admin"])

# Adaptive Plan Modification
from app.api.endpoints.adaptive_api import router as adaptive_router

app.include_router(adaptive_router, prefix="/api/v1")

# Outcome Prediction
from app.api.endpoints.prediction_api import router as prediction_router

app.include_router(prediction_router, prefix="/api/v1")

# Discharge Planning
from app.api.endpoints.discharge_api import router as discharge_router

app.include_router(discharge_router, prefix="/api/v1")

# Pipeline Health Dashboard (P2-02)
from app.api.endpoints.pipeline_health_api import router as pipeline_health_router

app.include_router(pipeline_health_router, prefix="/api/v1")
# 2026-07: progression_rules endpoint removed — hardcoded per-condition ProgressionRule table (mandate).

# FLT-07: Sync delete endpoint
try:
    from app.api.endpoints.sync_delete import router as sync_delete_router

    app.include_router(sync_delete_router)
except ImportError as _sync_del_err:
    # Every other router is imported at module top level and would crash boot
    # loudly on a broken import; this one silently vanished, so offline-sync
    # deletes would 404 in production with no signal. Log the drop.
    logging.getLogger(__name__).error(
        "FLT-07 sync_delete router NOT registered (import failed): %s", _sync_del_err
    )

# Clinic Admin panel
from app.api.endpoints.clinic_admin import router as clinic_admin_router

app.include_router(clinic_admin_router, prefix="/api/clinic", tags=["Clinic Admin"])

# AI audit hash chain — admin verify / anchor / run (system-admin only)
from app.api.endpoints.audit_chain_admin import router as audit_chain_admin_router

app.include_router(audit_chain_admin_router, prefix="/api/admin/audit-chain", tags=["Audit Chain"])

# INFRA-001: Granular health check endpoints (/health/ready, /health/live, /health/db, /health/redis, /health/llm)
from app.api.endpoints.health import router as health_router

app.include_router(health_router, tags=["Health"])


def _prompt_sanitizer_condition():
    """What the prompt sanitiser has seen on THIS instance.

    `blocked > 0` means input matched an injection/obfuscation pattern before it
    reached the clinical model. Reported unconditionally, zeros included.
    Best-effort: a health probe must never fail on its own instrumentation.
    """
    try:
        from app.services.rehab.prompt_sanitizer import get_sanitizer_stats

        st = get_sanitizer_stats() or {}
        blocked = int(st.get("total_blocked", 0) or 0)
        return {
            "scanned": int(st.get("total_scanned", 0) or 0),
            "blocked": blocked,
            "by_category": st.get("by_category") or {},
            "patterns": int(st.get("pattern_count", 0) or 0),
            "ok": blocked == 0,
            "scope": "instance",
        }
    except Exception:  # pragma: no cover
        return {"ok": None, "error": "unavailable", "scope": "instance"}


def _phi_at_rest_condition():
    """Best-effort: a health probe must never fail on its own instrumentation."""
    try:
        from app.core.phi_at_rest import audit

        return audit()
    except Exception:  # pragma: no cover
        return {"ok": None, "error": "unavailable"}


# Rendered from the shared TENANT_COLUMNS so /health asks the database the
# same question the CI coverage gate asks the ORM. Values are module-level
# identifiers, never user input.
_TENANT_COLS_SQL = ", ".join("'%s'" % c for c in TENANT_COLUMNS)


def _rls_condition():
    """Whether Row-Level Security actually applies to REQUEST traffic.

    Requests run on `app_engine`, which uses APP_DATABASE_URL when set and
    otherwise falls back to the admin DATABASE_URL. The admin role has
    BYPASSRLS, so that fallback silently disables every policy. Verified live
    2026-07-28: as `myrehab_app`, a clinic-22 row returns 0 under
    app.clinic_id=1; as the admin role it returns 1.

    `effective` is the load-bearing field: false means tenant isolation is
    app-layer only. Best-effort — a health probe must never fail on its own
    instrumentation.
    """
    db = None
    try:
        from sqlalchemy import text

        from app.db.database import SessionLocal

        db = SessionLocal()
        role, bypasses = db.execute(
            text(
                "SELECT current_user, "
                "(SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user)"
            )
        ).first()
        # COVERAGE, not just a count. The first version reported
        # `tables_protected: 25, effective: true` — true, but it never said 25 of
        # HOW MANY, so it read as an all-clear while 46 of 71 tenant-carrying
        # tables had no policy at all. A number without its denominator is not a
        # condition.
        cov = db.execute(
            text(
                f"""
                SELECT count(*) FILTER (WHERE t.is_tenant)                      AS tenant,
                       count(*) FILTER (WHERE t.is_tenant AND t.rls)            AS covered,
                       array_remove(array_agg(t.relname ORDER BY t.relname)
                           FILTER (WHERE t.is_tenant AND NOT t.rls), NULL)      AS uncovered
                FROM (
                    SELECT c.relname,
                           bool_or(a.attname IN ({_TENANT_COLS_SQL})) AS is_tenant,
                           c.relrowsecurity AS rls
                    FROM pg_class c
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    JOIN pg_attribute a ON a.attrelid = c.oid
                                       AND a.attnum > 0 AND NOT a.attisdropped
                    WHERE n.nspname = 'public' AND c.relkind = 'r'
                    GROUP BY c.relname, c.relrowsecurity
                ) t
                """
            )
        ).first()
        tenant = int((cov[0] if cov else 0) or 0)
        covered = int((cov[1] if cov else 0) or 0)
        uncovered = set((cov[2] if cov and len(cov) > 2 else None) or [])
        coverage = _rls_coverage_summary(
            tenant=tenant,
            covered=covered,
            uncovered=uncovered,
        )
        return {
            "request_role": str(role),
            "bypasses_rls": bool(bypasses),
            **coverage,
            # The role not bypassing is necessary but NOT sufficient: policies
            # that cover a third of the tenant surface are partial defence in
            # depth, and saying `effective: true` for that is the misleading
            # half-truth this replaces.
            "role_enforces": not bypasses,
            "effective": (not bypasses) and covered > 0,
            "fully_covered": (not bypasses) and coverage["fully_covered"],
        }
    except Exception:  # pragma: no cover
        return {"effective": None, "error": "unavailable"}
    finally:
        if db is not None:
            try:
                db.close()
            except Exception:
                pass


def _sms_outbox_condition():
    """Condition of the SMS outbox. Own short-lived session, fully guarded.

    Added because SMS failed 95% for ELEVEN DAYS with no signal anywhere:
    /health reported PHI, assignments, RLS, the sanitiser and the LLM, and
    nothing about the queue that delivers account-setup links. The defect was
    found only because someone happened to query the table.
    """
    db = None
    try:
        from app.db.database import SessionLocal
        from app.core.sms_outbox_health import audit

        db = SessionLocal()
        return audit(db)
    except Exception:  # pragma: no cover
        return {"ok": None, "error": "unavailable"}
    finally:
        if db is not None:
            try:
                db.close()
            except Exception:
                pass


def _assignment_guard_condition():
    """Open a short-lived session, flush this instance's buffer, read the total.

    Its own session on purpose: /health has no request-scoped db, and this must
    never hold or poison one the probe depends on. Fully guarded — a health
    probe that fails on its own instrumentation is worse than no instrumentation.
    """
    db = None
    try:
        from app.db.database import SessionLocal

        db = SessionLocal()
        return _assignment_guard_snapshot(db)
    except Exception:  # pragma: no cover
        return {"ok": None, "error": "unavailable", "scope": "instance"}
    finally:
        if db is not None:
            try:
                db.close()
            except Exception:
                pass


def _assignment_guard_snapshot(db=None):
    """CLUSTER-wide condition of the assignment filters.

    /health is polled per instance by Azure's health check, so each instance
    flushes its own buffer here and reads back the shared total. `scope` states
    which reading you got: "cluster" when the shared row was reachable,
    "instance" when it was not — a degraded reading must never be mistaken for a
    fleet-wide all-clear.

    Best-effort: a health probe must never fail on its own instrumentation.
    """
    try:
        from app.core.assignment_guard import flush_and_read, snapshot

        if db is None:
            out = snapshot()
            out["scope"] = "instance"
            return out
        return flush_and_read(db)
    except Exception:  # pragma: no cover
        return {"ok": None, "error": "unavailable"}


def _db_pool_budget_condition(
    actual_max_connections: Optional[int] = None, server_capacity: Optional[dict] = None
) -> dict:
    """Does total connection demand fit PostgreSQL's running ceiling?"""
    try:
        from app.db.database import (
            compute_pool_budget,
            evaluate_pool_budget_against_server,
        )

        b = compute_pool_budget()
        if actual_max_connections is not None:
            # The live instance count, so scale-out drift is reported rather
            # than discovered as 500s under load (RC-45). Best-effort and
            # never raising: 0 means "unknown", which is not a fault.
            observed = 0
            try:
                from app.core.rate_middleware import _observed_instances

                observed = _observed_instances()
            except Exception:  # noqa: BLE001 — health must never raise
                observed = 0
            return evaluate_pool_budget_against_server(
                b,
                actual_max_connections,
                observed_instances=observed,
                server_capacity=server_capacity,
            )
        return {
            **b,
            "configured_max_connections": b["max_connections"],
            "actual_max_connections": None,
            "configuration_matches_server": None,
            "overstates_capacity": None,
            "fits": b["worst_case_total"] + b["reserved"] <= b["max_connections"],
        }
    except Exception as exc:  # noqa: BLE001 — health must never raise
        return {"error": str(exc)[:160], "fits": None}


@app.get("/health", include_in_schema=False)
def health(
    request: Request,
    x_internal_probe: Optional[str] = Header(default=None, alias="X-Internal-Probe"),
):
    """Serving/database health for the orchestrator, with protected diagnostics.

    Anonymous success establishes database availability only. It does not
    certify provider access, policy approval or a completed clinical generation.
    /health/generation separately reports local configuration prerequisites;
    configuration failure does not turn liveness into a restart loop.
    """
    # Anonymous platform probes need a truthful serving/readiness signal, not
    # the application's internal security and infrastructure inventory.  The
    # detailed branch remains available to deploy/operations callers that
    # present the constant-time protected probe secret.
    from app.api.endpoints.health import _check_db, _probe_authorized

    # BUILD IDENTITY IS PART OF THE HEALTH CONTRACT.
    #
    # Until 2026-09-01 the running process could not state which build it was.
    # Every deployment attestation was therefore inferred from `az webapp
    # config` — which is the thing that drifts. It drifted: the ledger attested
    # 3dca73c while production was serving image 7106821, so a full
    # four-language acceptance run carried a build label that was simply wrong.
    # A claim that cannot be checked against the running process is not
    # evidence, so the process now says it on every probe and harnesses assert
    # on it.
    #
    # This does NOT reopen L-01. That finding is about leaking an exploitable
    # software/dependency version ("FastAPI 0.100.1" -> a CVE list); `version`
    # stays redacted below for exactly that reason. A git commit SHA of a
    # private repository is an opaque hash that maps to no public
    # vulnerability, and it is already published in the ACR image tag and
    # emitted as OTel `service.version`.
    from app.core.config import get_settings as _cfg

    _build = _cfg().GIT_COMMIT_SHA or "unknown"

    if not _probe_authorized(x_internal_probe):
        try:
            _check_db()
            return {"status": "ok", "service": "myrehab-backend", "build": _build}
        except Exception:
            from fastapi.responses import JSONResponse

            return JSONResponse(
                content={
                    "status": "error",
                    "service": "myrehab-backend",
                    "build": _build,
                },
                status_code=503,
            )

    result = {
        "status": "ok",
        "service": "myrehab-backend",
        "version": "ok",  # L-01 FIX: Do not expose exact version in unauthenticated endpoint
        # SEC-002: "redis" | "memory" | "disabled". Kept for existing consumers,
        # but it only ever described the MIDDLEWARE limiter — see rate_limiter
        # below for the condition of every limiter in the process.
        "rate_limiter_mode": get_rate_limiter_mode(),
        # Runtime condition of the doctor-assignment authorization filters.
        # `ok: false` means a query constrained itself to an ACTIVE assignment
        # without excluding ended episodes — the exact shape of the two defects
        # found on 2026-07-27. Reported unconditionally, including the zeros:
        # a key that disappears when the news is good is not instrumentation.
        "assignment_guard": _assignment_guard_condition(),
        # Is DB-level tenant isolation actually in force? `database.py` does
        # `APP_DATABASE_URL or DATABASE_URL`, so clearing that one setting
        # SILENTLY falls back to the admin role, which has BYPASSRLS — 25
        # policies across 20 tables go inert with no error anywhere. Reported
        # unconditionally so the fallback cannot happen unnoticed.
        "rls": _rls_condition(),
        # Which PHI-named columns are NOT encrypted at rest. `nurse_visits` held
        # a patient's name, home address, GPS coordinates, notes and vitals in
        # plaintext and nothing reported it — it was found by a human reading
        # model files, which does not scale to the next table someone adds.
        "phi_at_rest": _phi_at_rest_condition(),
        # The SMS outbox. 95% of messages dead-lettered for eleven days and
        # NOTHING reported it — account-setup links are how people first reach
        # the platform, so silent failure means they simply never arrive.
        "sms_outbox": _sms_outbox_condition(),
        # Prompt-injection defence. The sanitiser runs on every case history
        # (prompt_builder.py:29) but counted only in per-worker memory and was
        # reported NOWHERE — an injection attempt against the clinical LLM was
        # invisible. `scope` says instance, not cluster: unlike assignment_guard
        # these counters are not yet merged across the fleet, and a partial view
        # must declare itself rather than read as an all-clear.
        "prompt_sanitizer": _prompt_sanitizer_condition(),
        # Self-declared condition of ALL rate limiting: both limiters, the
        # weakest-wins effective mode, and whether limits are enforced across
        # instances or only per process.
        "rate_limiter": rate_limiter_condition(),
        # HOW this request's caller was identified. Rate limiting is only as
        # good as this key: behind Azure's front end `request.client.host` is
        # the platform, not the caller, and measured live 2026-07-26 NOTHING was
        # rate limited (27 failed logins -> 0 x 429 against 5/minute; 130
        # requests -> 0 x 429 against 100/minute). The key was invisible, so the
        # broken control looked healthy. Now every request states it.
        "client_ip": client_ip_condition(request),
        # Connection budget vs the server's ceiling. myrehab-pg allows 50; the
        # pool was hardcoded at 20+10 per process with no relationship to that,
        # so scaling to 2 instances demanded 120 and returned 10.8% HTTP 500
        # under load. `fits` is the assertion — a false here means the next
        # traffic burst exhausts Postgres.
        "db_pool_budget": _db_pool_budget_condition(),
    }

    # Build provenance for deploy verification. The exact commit is a version
    # disclosure (it pins the running code to a public tree, so a reader can diff
    # for unpatched CVEs), which is what L-01 above closed -- so it is gated on the
    # same internal-probe secret as /health/db and the ``details`` of /health/ready,
    # NOT added to the anonymous body. Anonymous callers still see "version":"ok".
    # Answers "is the image App Service is configured to pull actually running?",
    # which the container-config tag alone cannot: a configured-but-not-restarted
    # deploy leaves the tag updated while the old process serves.
    from app.core.config import get_settings

    result["commit_sha"] = get_settings().GIT_COMMIT_SHA

    from app.features.plan_generation.infrastructure.configured_policy import (
        generation_policy_condition,
    )

    result["clinical_policy"] = generation_policy_condition()

    degraded = False

    # These controls cannot be repaired by restarting the process, so they must
    # not turn the Azure liveness/readiness response into a restart loop.  They
    # do, however, determine whether the protected diagnostic response may call
    # itself healthy.  Anything other than an explicit True is degraded.
    control_checks = {
        "clinical_policy": result["clinical_policy"].get("ok"),
        "assignment_guard": result["assignment_guard"].get("ok"),
        "rls_fully_covered": result["rls"].get("fully_covered"),
        "phi_at_rest": result["phi_at_rest"].get("ok"),
        "sms_outbox": result["sms_outbox"].get("ok"),
    }
    failing_controls = [name for name, ok in control_checks.items() if ok is not True]
    result["diagnostic_status"] = {
        "status": "ok" if not failing_controls else "degraded",
        "failing_controls": failing_controls,
    }
    if failing_controls:
        degraded = True

    # Check 1: Database connectivity (CRITICAL — 503 if down)
    try:
        from app.db.database import (
            app_engine,
            engine,
            get_pool_status,
            read_server_connection_capacity,
        )

        server_capacity = None
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            # Alembic head as the DATABASE states it: the deploy gate compares
            # this with the image's head so schema drift is a number, not a
            # guess (config contract).
            # INSIDE A SAVEPOINT, and that is the whole point. On PostgreSQL a
            # failed statement aborts the WHOLE transaction, so catching the
            # Python exception is not enough: the connection is poisoned, and
            # the very next statement -- read_server_connection_capacity, just
            # below -- dies with InFailedSqlTransaction. That second error is
            # not caught here, reaches the outer handler, and /health answers
            # 503 database:"error" for a database that is completely healthy.
            #
            # Which matters well beyond a missing table: myrehab-deploy rolls
            # containers one at a time and RESTORES THE PREVIOUS RELEASE on a
            # failed health check. Any cause that makes this one diagnostic
            # query fail -- no alembic_version, a permission change, a
            # mid-migration window -- would roll back a good deploy.
            #
            # begin_nested() rolls back to the savepoint instead, so the
            # enclosing transaction survives any failure, not just this one.
            try:
                with conn.begin_nested():
                    _alembic_head = conn.execute(
                        text("SELECT version_num FROM alembic_version")
                    ).scalar()
            except Exception:  # noqa: BLE001 — a DB without alembic is reported, not fatal
                _alembic_head = None
            if conn.dialect.name == "postgresql":
                server_capacity = read_server_connection_capacity(conn, app_engine.url.username)
                actual_max_connections = server_capacity["maximum"]
            else:
                # SQLite is used by the hermetic API suite and has no server
                # connection ceiling. Preserve its configured-budget contract.
                actual_max_connections = int(
                    _db_pool_budget_condition()["configured_max_connections"]
                )
        result["database"] = "ok"
        # The process states its own configuration condition (config contract,
        # audit G §7): fingerprint, slot, alembic head, secret presence, provider
        # rows with their preflight verdicts, routing models, pricing coverage.
        try:
            from app.core.config_contract import attestation as _attest

            result["config_contract"] = _attest(get_settings(), alembic_head=_alembic_head)
            # Is PostgreSQL actually ENFORCING the currency invariants? An index
            # that exists is not an index that enforces: a failed concurrent
            # build leaves an INVALID one behind and production ran that way
            # (Graph 10). The process asks the catalogue rather than assuming.
            from app.db.critical_invariants import check as _invariants_check

            with engine.connect() as _inv_conn:
                result["config_contract"]["db_invariants"] = _invariants_check(_inv_conn)
        except Exception as _att_exc:  # noqa: BLE001 — health must never raise
            result["config_contract"] = {"error": str(_att_exc)[:160]}
        result["db_pool_budget"] = _db_pool_budget_condition(
            actual_max_connections, server_capacity
        )
        # DB-003: Expose connection pool statistics
        try:
            result["db_pool"] = get_pool_status()
        except Exception:
            result["db_pool"] = {"error": "pool_stats_unavailable"}
        if not result["db_pool_budget"]["fits"] or result["db_pool_budget"]["overstates_capacity"]:
            result["status"] = "error"
            result["database"] = "capacity_mismatch"
            from fastapi.responses import JSONResponse

            return JSONResponse(content=result, status_code=503)
    except Exception:
        result["status"] = "error"
        result["database"] = "error"
        from fastapi.responses import JSONResponse

        return JSONResponse(content=result, status_code=503)

    # Check 2: Exercise registry cache (important — empty cache = no exercises in plans)
    try:
        from app.services.db_exercise_registry import get_stats as _reg_stats

        from app.core.config import settings as _cfg

        _stats = _reg_stats()
        _total = _stats.get("total", 0)
        _verified = _stats.get("videos_verified", 0)
        result["exercise_cache"] = {
            "loaded": _total > 0,
            "count": _total,
            # The video pipeline has several ways to be silently half-broken:
            # VIDEO_BASE_URL unset, a linkage run that committed and then crashed
            # (observed 2026-07-25 — it linked all 1,014 rows and exited 1), or a
            # SAS that quietly expired. Every one of those leaves this endpoint
            # reporting "ok" while patients see no videos.
            #
            # These fields exist so that condition is an assertable number rather
            # than something found by reading container logs. The two booleans
            # separate "no host configured yet" from "host configured but nothing
            # linked" — indistinguishable from outside, completely different fixes.
            #
            # NOTE: this is the block /health actually returns. health.py has its
            # own _check_exercise_cache() whose dict is collapsed to a bare "ok"
            # string at health.py:247, so adding fields there alone surfaces
            # nothing here.
            "videos_verified": _verified,
            "video_coverage_pct": (round(100.0 * _verified / _total, 1) if _total else 0.0),
            "video_host_configured": bool(getattr(_cfg, "VIDEO_BASE_URL", "")),
            "video_query_configured": bool(getattr(_cfg, "VIDEO_URL_QUERY", "")),
        }
        if _total == 0:
            degraded = True
            result["exercise_cache"]["warning"] = "Exercise cache empty — plans will use fallback"
    except Exception:
        result["exercise_cache"] = {"loaded": False, "error": "cache_check_failed"}
        degraded = True

    # Check 2b: SMS queue is being drained (important — a wedged worker strands
    # OTPs while /auth/register still returns 200, so nothing else surfaces it).
    try:
        from app.core.config import get_settings as _get_settings_sms

        _sms_settings = _get_settings_sms()
        if _sms_settings.SMS_ENABLED and _sms_settings.SMS_ASYNC_ENABLED:
            from app.db.database import SessionLocal
            from app.services.sms_async import count_stuck_jobs

            _threshold = int(_sms_settings.SMS_STUCK_JOB_ALERT_MINUTES)
            _db = SessionLocal()
            try:
                _stuck = count_stuck_jobs(_db, _threshold)
            finally:
                _db.close()
            result["sms_queue"] = {"stuck_jobs": _stuck, "threshold_minutes": _threshold}
            if _stuck:
                degraded = True
                result["sms_queue"]["warning"] = (
                    f"{_stuck} SMS job(s) queued and due for over {_threshold}m — "
                    "the SMS worker is not draining the queue"
                )
    except Exception:
        result["sms_queue"] = {"error": "sms_queue_check_failed"}

    # Check 2c: plan-generation jobs are actually being executed.
    #
    # A queued/running row whose owner is gone is a doctor's paid generation
    # sitting dead in the queue. Nothing else surfaces it: the job endpoint used
    # to report "running" for a job no process was touching, so the only way to
    # notice was to wait for a completion that never arrived. `stuck` makes that
    # condition a number the platform states about itself on every probe.
    try:
        from app.db.database import SessionLocal as _PJSession
        from app.features.plan_generation.jobs.identity import (
            HEARTBEAT_STALE_SECONDS as _PJ_STALE,
        )
        from app.features.plan_generation.jobs.recovery import (
            count_stuck_jobs as _pj_stuck,
        )

        _pj_db = _PJSession()
        try:
            _pj = _pj_stuck(_pj_db)
        finally:
            _pj_db.close()
        result["plan_jobs"] = {
            "in_flight": _pj["in_flight"],
            "stuck": _pj["stuck"],
            "stale_after_seconds": _PJ_STALE,
        }
        if _pj["stuck"]:
            degraded = True
            result["plan_jobs"]["warning"] = (
                f"{_pj['stuck']} plan generation job(s) are queued/running with no "
                "live worker — nothing is executing them"
            )
    except Exception:
        result["plan_jobs"] = {"error": "plan_jobs_check_failed"}

    # Check 3: LLM API key configured (important — no key = no AI generation)
    try:
        from app.core.config import get_settings

        _settings = get_settings()
        _has_claude = bool(_settings.ANTHROPIC_API_KEY)
        from app.features.plan_generation.infrastructure.generation_readiness import _provider_configured

        # Use the same admitted rows/environment bootstrap as generation
        # readiness. A legacy vendor key is not the active clinical provider.
        _provider_credentials = _provider_configured()
        result["llm"] = {
            "claude_configured": _has_claude,
            "openai_configured": bool(_settings.OPENAI_API_KEY),
            "any_llm_configured": _provider_credentials,
        }
        # Startup LLM preflight result — the model + key VALIDATED with a live
        # 1-token call at boot (not just "is the key present"). A post-deploy
        # smoke test can assert result["llm"]["preflight"]["ok"] is true.
        _pf_state = getattr(app.state, "llm_preflight", None)
        if isinstance(_pf_state, dict):
            result["llm"]["preflight"] = {
                k: _pf_state.get(k)
                for k in ("ok", "transient", "model", "error_type", "message", "latency_ms")
            }
            if _pf_state.get("ok") is False and not _pf_state.get("transient"):
                degraded = True
        if _provider_credentials is False:
            degraded = True
            result["llm"]["warning"] = "No admitted generation provider credentials are configured"
        elif _provider_credentials is None:
            degraded = True
            result["llm"]["warning"] = "Generation provider configuration is not verified"
        # AI-001: Circuit breaker status per LLM provider
        try:
            # PLAN_CHAIN_MARKER_main
            from app.services.llm_router import get_llm_router

            _llm_router = get_llm_router()
            from app.services.circuit_breaker import get_all_provider_statuses
            from app.features.plan_generation.infrastructure.llm_factory import (
                get_plan_chain_status,
            )

            result["llm_providers"] = get_all_provider_statuses(_llm_router._breakers)
            try:
                result["llm_plan_generation_providers"] = get_plan_chain_status()
            except Exception:
                result["llm_plan_generation_providers"] = {"error": "plan_chain_status_failed"}

            # Embedding tier. NOT covered by the breakers above: embeddings call
            # the provider SDK directly (vector_evidence_search._get_embedding),
            # so llm_providers can read state=closed failures=0 while every
            # embedding call is failing. That happened in production — a 100%
            # embedding outage (provider out of quota) with /health reporting a
            # healthy openai provider throughout, which in turn silently disabled
            # evidence retrieval for plan generation.
            try:
                from app.services.vector_evidence_search import get_vector_search_stats

                _vs = get_vector_search_stats()
                _calls = _vs.get("embed_calls") or 0
                _fails = _vs.get("embed_failures") or 0
                _emb = {
                    "calls": _calls,
                    "failures": _fails,
                    "last_error": _vs.get("embed_last_error"),
                    "cache_size": _vs.get("embedding_cache_size"),
                }
                # "Every attempt failed" is the signal, not raw failure count: a
                # cache-warm process legitimately makes few calls. Requires at
                # least one attempt so an idle process is not called degraded.
                _emb["healthy"] = not (_calls > 0 and _fails >= _calls)
                result["embeddings"] = _emb
                if not _emb["healthy"]:
                    degraded = True
                    _emb["warning"] = (
                        "every embedding attempt failed — evidence retrieval returns "
                        "nothing, so plan generation cannot ground invented content"
                    )
            except Exception:
                result["embeddings"] = {"error": "embedding_status_failed"}
        except Exception:
            result["llm_providers"] = {"error": "circuit_breaker_check_failed"}
    except Exception:
        result["llm"] = {"error": "config_check_failed"}
        degraded = True

    # Check 4: Critical seed data (medication rules + evidence societies from Fix #3)
    try:
        from app.db.database import SessionLocal

        _db = SessionLocal()
        try:
            from app.models.evidence_society import EvidenceSociety

            _soc_count = _db.query(EvidenceSociety).count()
            result["seed_data"] = {"evidence_societies": _soc_count}
            if _soc_count == 0:
                degraded = True
                result["seed_data"]["warning"] = (
                    "Seed data incomplete — run POST /api/admin/registry/seed"
                )
        finally:
            _db.close()
    except Exception:
        result["seed_data"] = {"error": "seed_check_failed"}

    # SEC-002: Warn if rate limiter is running in degraded (in-memory) mode
    _rl_mode = get_rate_limiter_mode()
    if _rl_mode == "memory" and os.getenv("USE_REDIS_RATE_LIMIT", "false").lower() == "true":
        degraded = True
        result["rate_limiter_warning"] = (
            "Running in-memory fallback (Redis unavailable). Limits are reduced."
        )

    # A limiter that reports "redis" while the decorator limits (login, OTP, AI
    # plan generation) stay in per-process memory is a control that is weaker
    # than the system claims. That must be loud, not merely visible in a nested
    # field nobody reads.
    _rl = rate_limiter_condition()
    result["rate_limiter"] = _rl
    if (_rl.get("store") or {}).get("healthy") is False:
        degraded = True
        result["rate_limiter_store_unavailable"] = True
    if _rl["split_brain"]:
        degraded = True
        result["rate_limiter_split_brain"] = (
            "The two rate limiters disagree about whether limits are shared. "
            "Auth brute-force protection is weaker than rate_limiter_mode implies."
        )
    # Per-process counters are correct at exactly ONE instance. Above that every
    # limit is silently multiplied by the instance count — "5 login attempts per
    # minute" becomes 5N. Detected from the shared table, not left to be
    # remembered when someone scales out.
    if _rl.get("under_enforced"):
        degraded = True
        result["rate_limiter_under_enforced"] = (
            f"{_rl.get('observed_instances')} live instances with per-process rate "
            "limits: every limit is effectively multiplied by that count. Set "
            "RATE_LIMIT_BACKEND=postgres to share counters."
        )

    if degraded:
        result["status"] = "degraded"

    return result


# BUG-7 migration moved into lifespan() — see MED-02 fix above


# ============================================================================
# CRIT-03 FIX: Admin-only endpoint with JWT + RBAC (replaces hardcoded secret)
# ============================================================================
def _admin_required():
    """Lazy-loaded admin dependency to avoid circular imports at startup."""
    from app.api.deps import get_current_user

    async def _check(current_user=Depends(get_current_user)):
        if current_user.role != "admin":
            raise HTTPException(
                status_code=http_status.HTTP_403_FORBIDDEN, detail="Admin access required"
            )
        return current_user

    return _check


@app.post("/admin/seed-exercises", tags=["admin"])
def seed_exercises_endpoint(
    current_user=Depends(_admin_required()),
):
    """Seed missing exercises into DB from all 14 registries. Idempotent, admin-only.

    CRIT-03 FIX: Replaced hardcoded secret with JWT authentication + admin RBAC.
    Requires valid JWT token with admin role.
    """
    try:
        from app.db.database import SessionLocal
        from app.services.db_seeder import seed_exercises

        db = SessionLocal()
        try:
            count = seed_exercises(db)
            db.commit()
            # RC7: refresh the in-memory exercise registry so newly seeded
            # exercises are visible to the running process without a restart.
            # (The symbol is refresh_cache, NOT load_exercises_from_db — the
            # latter never existed and the prior bare `except: pass` hid the
            # ImportError, so the cache silently never refreshed.)
            try:
                from app.services.db_exercise_registry import refresh_cache

                refresh_cache(db)
            except Exception as cache_exc:
                logger.warning(
                    "[Admin] Exercise registry cache refresh failed after seed "
                    "(new exercises will appear after next restart): %s",
                    cache_exc,
                )
            logger.info(f"[Admin] Exercises seeded by admin user_id={current_user.id}: {count} new")
            return {
                "status": "success",
                "new_exercises_seeded": count,
                "admin_user_id": current_user.id,
            }
        finally:
            db.close()
    except Exception as e:
        logger.error(f"[Admin] Seed exercises failed: {e}")
        return {"status": "error", "detail": str(e)}
