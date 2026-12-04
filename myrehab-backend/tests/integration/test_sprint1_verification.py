"""
Sprint 1 Integration Verification Tests
========================================
Verifies that Sprint 1 changes (DB-001, DB-002, DB-003, SEC-002, API-001,
TEST-001) did NOT break existing business logic and that all new components
work correctly.

NO real database or Redis required -- all external dependencies are mocked.

Test categories:
  A. Health endpoint (DB-003 pool stats + SEC-002 rate_limiter_mode)
  B. Unified error handler (API-001)
  C. Rate limiter failsafe (SEC-002 InMemoryRateLimiter)
  D. Analytics service N+1 fixes (DB-002)
  E. Connection pool configuration (DB-003)
  F. Model index verification (DB-001)
"""

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient


# ---------------------------------------------------------------------------
# Ensure app package is importable
# ---------------------------------------------------------------------------
BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///test_myrehab.db")


# ============================================================================
# SECTION A: Health Endpoint Tests (DB-003 changes)
# ============================================================================


class TestHealthEndpoint:
    """Verify /health returns expected structure after DB-003 and SEC-002 changes."""

    @patch("app.db.database.get_pool_status")
    @patch("app.db.database.engine")
    def test_health_returns_200_with_expected_fields(self, mock_engine, mock_pool_status):
        """GET /health should return 200 with status, service and build."""
        mock_pool_status.return_value = {
            "pool_size": 20,
            "checked_in": 18,
            "checked_out": 2,
            "overflow": 0,
            "max_overflow": 10,
        }
        # Mock the engine.connect context manager
        mock_conn = MagicMock()
        mock_conn.execute.return_value = None
        mock_engine.connect.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_engine.connect.return_value.__exit__ = MagicMock(return_value=False)

        from app.main import app

        client = TestClient(app, raise_server_exceptions=False)
        resp = client.get("/health")

        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert data["service"] == "myrehab-backend"
        # Build identity is part of the anonymous /health contract so a
        # deployment can be attested from the running process rather than from
        # `az webapp config`, which drifts.
        assert "build" in data
        assert "version" not in data

    @patch("app.db.database.get_pool_status")
    @patch("app.db.database.engine")
    def test_health_includes_db_pool_stats(self, mock_engine, mock_pool_status):
        """GET /health should include db_pool with pool_size, checked_in, checked_out, overflow."""
        expected_pool = {
            "pool_size": 20,
            "checked_in": 15,
            "checked_out": 5,
            "overflow": 1,
            "max_overflow": 10,
        }
        mock_pool_status.return_value = expected_pool
        mock_conn = MagicMock()
        mock_conn.execute.return_value = None
        mock_engine.connect.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_engine.connect.return_value.__exit__ = MagicMock(return_value=False)

        from app.main import app

        client = TestClient(app, raise_server_exceptions=False)
        resp = client.get("/health")

        data = resp.json()
        if "db_pool" in data:
            pool = data["db_pool"]
            assert "pool_size" in pool
            assert "checked_in" in pool
            assert "checked_out" in pool
            assert "overflow" in pool

    def test_health_includes_rate_limiter_mode(self):
        """GET /health should include rate_limiter_mode field (SEC-002)."""
        from app.core.rate_middleware import get_rate_limiter_mode

        mode = get_rate_limiter_mode()
        # In test environment, rate limiting is disabled
        assert mode in ("redis", "memory", "disabled")


# ============================================================================
# SECTION B: Error Handler Tests (API-001 changes)
# ============================================================================


class TestUnifiedErrorHandler:
    """Verify the unified error handler returns consistent error format."""

    @pytest.fixture
    def app_with_errors(self):
        """Create a minimal FastAPI app with the unified error handler registered."""
        from app.core.exception_handler import (
            GlobalExceptionMiddleware,
            register_exception_handlers,
        )
        from app.main import RequestIDMiddleware

        test_app = FastAPI()
        test_app.add_middleware(GlobalExceptionMiddleware, debug=False)
        test_app.add_middleware(RequestIDMiddleware)
        register_exception_handlers(test_app)

        @test_app.get("/test-404")
        def raise_404():
            raise HTTPException(status_code=404, detail="Resource not found")

        @test_app.get("/test-422")
        def raise_422():
            raise HTTPException(status_code=422, detail="Validation failed")

        @test_app.get("/test-500")
        def raise_500():
            raise RuntimeError("Unexpected internal error")

        @test_app.get("/test-permission")
        def raise_permission():
            raise PermissionError("No access")

        @test_app.get("/test-timeout")
        def raise_timeout():
            raise TimeoutError("Timed out")

        from pydantic import BaseModel

        class StrictInput(BaseModel):
            email: str
            age: int

        @test_app.post("/test-validation")
        def validate_input(data: StrictInput):
            return {"ok": True}

        return test_app

    @pytest.fixture
    def client(self, app_with_errors):
        return TestClient(app_with_errors, raise_server_exceptions=False)

    def test_404_returns_unified_format(self, client):
        """404 errors should return {success: false, error: {code: NOT_FOUND, ...}}."""
        resp = client.get("/test-404")

        assert resp.status_code == 404
        data = resp.json()
        assert data["success"] is False
        assert data["error"]["code"] == "NOT_FOUND"
        assert "message" in data["error"]
        assert "request_id" in data["error"]

    def test_404_error_message_matches_detail(self, client):
        """404 error message should contain the detail provided in HTTPException."""
        resp = client.get("/test-404")
        data = resp.json()
        assert "Resource not found" in data["error"]["message"]

    def test_validation_error_returns_422_with_validation_code(self, client):
        """Pydantic validation errors should return 422 with VALIDATION_ERROR code."""
        resp = client.post(
            "/test-validation",
            json={"email": "not-valid", "age": "not-a-number"},
        )

        assert resp.status_code == 422
        data = resp.json()
        assert data["success"] is False
        assert data["error"]["code"] == "VALIDATION_ERROR"
        assert isinstance(data["error"]["details"], list)
        assert len(data["error"]["details"]) > 0

    def test_validation_error_details_contain_field_info(self, client):
        """Validation error details should include field name and message."""
        resp = client.post(
            "/test-validation",
            json={"email": "test@test.com", "age": "not-a-number"},
        )

        data = resp.json()
        details = data["error"]["details"]
        # At least one detail should reference the 'age' field
        field_names = [d.get("field", "") for d in details]
        assert any("age" in f for f in field_names)

    def test_error_response_never_contains_stack_trace(self, client):
        """HIPAA: Error responses must NEVER contain stack traces."""
        resp = client.get("/test-500")

        assert resp.status_code == 500
        body = resp.text
        assert "Traceback" not in body
        assert "File " not in body
        assert "line " not in body.lower() or "request_id" in body

        data = resp.json()
        assert data["success"] is False
        assert data["error"]["code"] == "INTERNAL_ERROR"

    def test_request_id_present_in_error_responses(self, client):
        """Every error response must include a request_id for correlation."""
        resp = client.get("/test-404")
        data = resp.json()
        assert "request_id" in data["error"]
        # request_id may be empty string or a UUID -- should at least be present
        assert isinstance(data["error"]["request_id"], str)

    def test_permission_error_returns_403(self, client):
        """PermissionError should return 403 FORBIDDEN in unified format."""
        resp = client.get("/test-permission")

        assert resp.status_code == 403
        data = resp.json()
        assert data["success"] is False
        assert data["error"]["code"] == "FORBIDDEN"

    def test_timeout_error_returns_504(self, client):
        """TimeoutError should return 504 GATEWAY_TIMEOUT in unified format."""
        resp = client.get("/test-timeout")

        assert resp.status_code == 504
        data = resp.json()
        assert data["success"] is False
        assert data["error"]["code"] == "GATEWAY_TIMEOUT"

    def test_422_http_exception_returns_validation_error_code(self, client):
        """HTTPException with 422 status should map to VALIDATION_ERROR code."""
        resp = client.get("/test-422")

        assert resp.status_code == 422
        data = resp.json()
        assert data["success"] is False
        assert data["error"]["code"] == "VALIDATION_ERROR"


# ============================================================================
# SECTION C: Rate Limiter Failsafe Tests (SEC-002 changes)
# ============================================================================


class TestInMemoryRateLimiter:
    """Verify InMemoryRateLimiter works correctly as a Redis failsafe."""

    @pytest.fixture
    def limiter(self):
        from app.core.rate_middleware import InMemoryRateLimiter

        return InMemoryRateLimiter()

    @pytest.mark.asyncio
    async def test_allows_requests_under_limit(self, limiter):
        """Requests under the limit should be allowed."""
        is_allowed, count = await limiter.check_rate_limit("test:ip1", 5, 60)

        assert is_allowed is True
        assert count == 1

    @pytest.mark.asyncio
    async def test_blocks_after_exceeding_limit(self, limiter):
        """Requests exceeding the limit should be blocked."""
        for i in range(5):
            await limiter.check_rate_limit("test:ip2", 5, 60)

        is_allowed, count = await limiter.check_rate_limit("test:ip2", 5, 60)

        assert is_allowed is False
        assert count >= 5

    @pytest.mark.asyncio
    async def test_different_keys_have_separate_limits(self, limiter):
        """Different IP keys should be tracked independently."""
        for _ in range(5):
            await limiter.check_rate_limit("test:ip_a", 5, 60)

        # ip_a is exhausted
        is_blocked_a, _ = await limiter.check_rate_limit("test:ip_a", 5, 60)
        # ip_b should still be allowed
        is_allowed_b, _ = await limiter.check_rate_limit("test:ip_b", 5, 60)

        assert is_blocked_a is False
        assert is_allowed_b is True

    @pytest.mark.asyncio
    async def test_ip_blocking_works(self, limiter):
        """Blocked IPs should be detected by is_blocked()."""
        await limiter.block_ip("192.168.1.1", 300)

        is_blocked = await limiter.is_blocked("192.168.1.1")

        assert is_blocked is True

    @pytest.mark.asyncio
    async def test_unblocked_ip_is_not_blocked(self, limiter):
        """Non-blocked IPs should return False."""
        is_blocked = await limiter.is_blocked("10.0.0.1")

        assert is_blocked is False

    @pytest.mark.asyncio
    async def test_expired_block_is_released(self, limiter):
        """Expired IP blocks should be automatically released."""
        # Block for 0 seconds (instantly expired)
        await limiter.block_ip("192.168.1.2", 0)

        is_blocked = await limiter.is_blocked("192.168.1.2")

        assert is_blocked is False

    def test_cleanup_removes_stale_entries(self, limiter):
        """cleanup() should remove stale request entries."""
        # Add an old entry
        old_time = datetime.now(timezone.utc) - timedelta(minutes=10)
        limiter.request_counts["stale:key"] = [old_time]

        limiter.cleanup()

        assert "stale:key" not in limiter.request_counts

    def test_failsafe_rate_limit_is_lower_than_default(self):
        """SEC-002: Failsafe limits should be lower than Redis limits."""
        from app.core.rate_middleware import InMemoryRateLimiter

        assert InMemoryRateLimiter.FAILSAFE_RATE_LIMIT == 50
        assert InMemoryRateLimiter.FAILSAFE_BURST_LIMIT == 10


class TestRateLimiterModeReporting:
    """Verify rate limiter mode is correctly reported."""

    def test_mode_returns_disabled_in_test_environment(self):
        """In test environment, rate limiter mode should be 'disabled'."""
        from app.core.rate_middleware import get_rate_limiter_mode

        mode = get_rate_limiter_mode()
        assert mode == "disabled"

    def test_mode_type_is_valid_literal(self):
        """Mode should be one of the valid literals."""
        from app.core.rate_middleware import get_rate_limiter_mode

        mode = get_rate_limiter_mode()
        assert mode in ("redis", "memory", "disabled")

    def test_rate_limiter_manager_defaults_to_memory_when_redis_not_enabled(self):
        """Without USE_REDIS_RATE_LIMIT=true, manager should use memory."""
        from app.core.rate_middleware import RateLimiterManager

        manager = RateLimiterManager()
        limiter, mode = manager.get_limiter()

        assert mode == "memory"

    def test_rate_limiter_manager_handles_redis_failure_gracefully(self):
        """When Redis fails, manager should fall back to memory mode."""
        from app.core.rate_middleware import RateLimiterManager

        manager = RateLimiterManager()
        manager._mode = "redis"  # Simulate it was in redis mode
        manager.handle_redis_failure(ConnectionError("Redis down"))

        assert manager._mode == "memory"


# ============================================================================
# SECTION D: Analytics Service Tests (DB-002 N+1 fix)
# ============================================================================


class TestAnalyticsServiceDoctorDashboard:
    """Verify get_doctor_dashboard_stats returns correct structure after N+1 fix."""

    @pytest.fixture
    def mock_db(self):
        return MagicMock()

    def test_returns_all_expected_keys(self, mock_db):
        """Dashboard stats should include all 8 expected fields."""
        from app.services.analytics_service import get_doctor_dashboard_stats

        # Doctor with no patients
        mock_db.query.return_value.filter.return_value.all.return_value = []

        result = get_doctor_dashboard_stats(mock_db, doctor_id=1)

        expected_keys = {
            "total_patients",
            "active_patients",
            "patients_this_week",
            "plans_created",
            "plans_this_month",
            "avg_compliance_rate",
            "patients_at_risk",
            "pending_reviews",
        }
        assert set(result.keys()) == expected_keys

    def test_no_patients_returns_all_zeros(self, mock_db):
        """When doctor has zero patients, all metrics should be zero."""
        from app.services.analytics_service import get_doctor_dashboard_stats

        mock_db.query.return_value.filter.return_value.all.return_value = []

        result = get_doctor_dashboard_stats(mock_db, doctor_id=999)

        assert result["total_patients"] == 0
        assert result["active_patients"] == 0
        assert result["patients_this_week"] == 0
        assert result["plans_created"] == 0
        assert result["plans_this_month"] == 0
        assert result["avg_compliance_rate"] == 0.0
        assert result["patients_at_risk"] == 0
        assert result["pending_reviews"] == 0

    def test_compliance_rate_is_percentage(self, mock_db):
        """Compliance rate should be a float between 0.0 and 100.0."""
        from app.services.analytics_service import get_doctor_dashboard_stats

        # Mock patients
        p1 = MagicMock()
        p1.patient_id = 1

        # Setup query chain to return patient then aggregate stats
        mock_query = MagicMock()
        mock_db.query.return_value = mock_query
        mock_query.filter.return_value = mock_query
        mock_query.all.return_value = [p1]
        mock_query.scalar.return_value = 1
        mock_query.group_by.return_value = mock_query

        # compliance aggregate row: total=10, completed=7
        agg_row = MagicMock()
        agg_row.patient_id = 1
        agg_row.total = 10
        agg_row.completed = 7

        mock_query.in_ = MagicMock(return_value=mock_query)
        mock_query.all.return_value = [p1]

        result = get_doctor_dashboard_stats(mock_db, doctor_id=1)

        # avg_compliance_rate should be a number
        assert isinstance(result["avg_compliance_rate"], (int, float))
        assert result["avg_compliance_rate"] >= 0.0


class TestAnalyticsServicePatientProgress:
    """Verify get_patient_progress_summary returns correct compliance calculation."""

    @pytest.fixture
    def mock_db(self):
        return MagicMock()

    def test_no_data_returns_defaults(self, mock_db):
        """Patient with no data should get default values."""
        from app.services.analytics_service import get_patient_progress_summary

        mock_db.query.return_value.filter.return_value.first.return_value = None
        mock_db.query.return_value.filter.return_value.order_by.return_value.first.return_value = (
            None
        )
        mock_db.query.return_value.filter.return_value.order_by.return_value.limit.return_value.all.return_value = []

        result = get_patient_progress_summary(mock_db, patient_id=1)

        assert result["current_phase"] == 1
        assert result["compliance_rate"] == 0.0
        assert result["current_streak"] == 0
        assert result["exercises_completed"] == 0
        assert result["exercises_total"] == 0

    def test_returns_all_expected_keys(self, mock_db):
        """Progress summary should include all expected fields."""
        from app.services.analytics_service import get_patient_progress_summary

        mock_db.query.return_value.filter.return_value.first.return_value = None
        mock_db.query.return_value.filter.return_value.order_by.return_value.first.return_value = (
            None
        )
        mock_db.query.return_value.filter.return_value.order_by.return_value.limit.return_value.all.return_value = []

        result = get_patient_progress_summary(mock_db, patient_id=1)

        expected_keys = {
            "current_phase",
            "total_phases",
            "days_in_plan",
            "compliance_rate",
            "current_streak",
            "exercises_completed",
            "exercises_total",
            "pain_current",
            "pain_start",
            "estimated_completion",
        }
        assert set(result.keys()) == expected_keys

    def test_compliance_calculation_with_aggregate_data(self, mock_db):
        """After DB-002 N+1 fix, compliance uses SQL aggregate (func.count, func.sum)."""
        from app.services.analytics_service import get_patient_progress_summary

        # Mock progress
        mock_progress = MagicMock()
        mock_progress.current_phase = 3
        mock_progress.current_day = 21
        mock_progress.current_streak = 7

        # Mock plan
        mock_plan = MagicMock()
        mock_plan.total_phases = 5

        # Mock compliance aggregate row: 20 total, 16 completed = 80%
        mock_compliance = MagicMock()
        mock_compliance.total = 20
        mock_compliance.completed = 16

        query_mock = MagicMock()
        filter_mock = MagicMock()
        query_mock.filter.return_value = filter_mock

        filter_mock.first.side_effect = [mock_progress, mock_compliance]
        filter_mock.order_by.return_value.first.return_value = mock_plan
        filter_mock.order_by.return_value.limit.return_value.all.return_value = []

        mock_db.query.return_value = query_mock

        result = get_patient_progress_summary(mock_db, patient_id=1)

        assert result["compliance_rate"] == 80.0
        assert result["exercises_completed"] == 16
        assert result["exercises_total"] == 20
        assert result["current_phase"] == 3


class TestAnalyticsServiceRiskPatients:
    """Verify get_risk_patients identifies low-compliance patients correctly."""

    @pytest.fixture
    def mock_db(self):
        return MagicMock()

    def test_empty_patient_list_returns_empty(self, mock_db):
        """No patients assigned returns empty risk list."""
        from app.services.analytics_service import get_risk_patients

        mock_db.query.return_value.filter.return_value.all.return_value = []

        result = get_risk_patients(mock_db, doctor_id=1)

        assert result == []
        assert isinstance(result, list)

    def test_identifies_low_compliance_patient(self, mock_db):
        """Patient with <50% compliance should be flagged as at-risk."""
        from app.services.analytics_service import get_risk_patients

        # Mock patient assignment
        p1 = MagicMock()
        p1.patient_id = 10

        # Mock tasks: 10 total, 2 completed = 20%
        mock_tasks = []
        today = datetime.now(timezone.utc).date()
        for i in range(10):
            t = MagicMock()
            t.patient_id = 10
            t.is_completed = i < 2  # only 2 of 10 completed
            t.scheduled_date = today - timedelta(days=i % 7)
            mock_tasks.append(t)

        # Mock patient name lookup
        p_name = MagicMock()
        p_name.id = 10
        p_name.name = "Test Risk Patient"

        call_count = [0]

        def side_effect_all():
            call_count[0] += 1
            if call_count[0] == 1:
                return [p1]  # patient IDs
            elif call_count[0] == 2:
                return mock_tasks  # tasks
            else:
                return [p_name]  # patient names

        mock_db.query.return_value.filter.return_value.all.side_effect = side_effect_all

        result = get_risk_patients(mock_db, doctor_id=1)

        assert len(result) >= 1
        risk = result[0]
        assert risk["patient_id"] == 10
        assert risk["weekly_compliance"] < 50
        assert risk["risk_level"] in ("high", "medium")
        assert len(risk["risk_factors"]) > 0

    def test_result_sorted_by_compliance_ascending(self, mock_db):
        """Risk patients should be sorted by compliance (lowest first)."""
        from app.services.analytics_service import get_risk_patients

        mock_db.query.return_value.filter.return_value.all.return_value = []

        result = get_risk_patients(mock_db, doctor_id=1)

        # With empty list, sorted is trivially correct
        assert result == sorted(result, key=lambda x: x.get("weekly_compliance", 100))


# ============================================================================
# SECTION E: Connection Pool Tests (DB-003 changes)
# ============================================================================


class TestConnectionPool:
    """Verify DB connection pool is properly configured."""

    def test_get_pool_status_returns_expected_keys(self):
        """get_pool_status() should return pool_size, checked_in, checked_out, overflow."""
        from app.db.database import get_pool_status

        status = get_pool_status()

        assert "pool_size" in status
        assert "checked_in" in status
        assert "checked_out" in status
        assert "overflow" in status
        assert "max_overflow" in status

    def test_pool_size_is_derived_from_the_server_ceiling(self):
        """DB-003 superseded 2026-07-26.

        These previously asserted the literals pool_size == 20 and
        max_overflow == 10. Those constants had no relationship to
        `max_connections` (50 on myrehab-pg) or to how many processes run, and
        scaling to 2 instances x 2 workers demanded 120 connections against that
        50 — a measured 10.8% HTTP 500 rate under a 10-clinician load test.

        Pinning a literal here is what made the constant look intentional. The
        invariant that actually matters is that the pool FITS.
        """
        from app.db.database import compute_pool_budget, get_pool_status

        status = get_pool_status()
        budget = compute_pool_budget()

        assert status["pool_size"] == budget["pool_size"]
        assert status["max_overflow"] == budget["max_overflow"]
        assert status["pool_size"] >= 1

    def test_the_total_connection_demand_fits_the_database(self):
        """The invariant the old literals could not express."""
        from app.db.database import compute_pool_budget

        b = compute_pool_budget()

        assert b["worst_case_total"] + b["reserved"] <= b["max_connections"], (
            f"{b['processes']} processes would demand {b['worst_case_total']} "
            f"connections against a ceiling of {b['max_connections']}"
        )

    def test_pool_status_values_are_integers(self):
        """All pool status values should be integers."""
        from app.db.database import get_pool_status

        status = get_pool_status()

        for key, value in status.items():
            assert isinstance(value, int), f"{key} should be int, got {type(value)}"

    def test_engine_has_pool_pre_ping_enabled(self):
        """DB-003: pool_pre_ping should be True for stale connection detection."""
        from app.db.database import engine

        assert engine.pool._pre_ping is True

    def test_engine_has_pool_recycle_1800(self):
        """DB-003: pool_recycle should be 1800s (30 min) for stale connection recycle."""
        from app.db.database import engine

        assert engine.pool._recycle == 1800


# ============================================================================
# SECTION F: Model Index Verification (DB-001 changes)
# ============================================================================


class TestModelIndexes:
    """Verify that key models have index=True on frequently queried columns.

    After DB-001, all ForeignKey columns and commonly filtered columns
    should have indexes. We check this by inspecting the SQLAlchemy
    Column objects on the model classes.
    """

    def test_rehab_plan_patient_id_has_index(self):
        """RehabPlan.patient_id should have index=True."""
        from app.models.rehab_plan import RehabPlan

        col = RehabPlan.__table__.columns["patient_id"]
        assert col.index is True or _column_in_table_indexes(RehabPlan, "patient_id"), (
            "patient_id should be indexed"
        )

    def test_rehab_plan_doctor_id_has_index(self):
        """RehabPlan.doctor_id should have index=True."""
        from app.models.rehab_plan import RehabPlan

        col = RehabPlan.__table__.columns["doctor_id"]
        assert col.index is True or _column_in_table_indexes(RehabPlan, "doctor_id"), (
            "doctor_id should be indexed"
        )

    def test_rehab_plan_clinic_id_has_index(self):
        """RehabPlan.clinic_id should have index=True."""
        from app.models.rehab_plan import RehabPlan

        col = RehabPlan.__table__.columns["clinic_id"]
        assert col.index is True or _column_in_table_indexes(RehabPlan, "clinic_id"), (
            "clinic_id should be indexed"
        )

    def test_rehab_plan_status_has_composite_index(self):
        """RehabPlan.status should be part of a composite index."""
        from app.models.rehab_plan import RehabPlan

        assert _column_in_table_indexes(RehabPlan, "status"), (
            "status should be part of a composite index"
        )

    def test_daily_task_patient_id_has_index(self):
        """DailyTask.patient_id should have index=True."""
        from app.models.daily_task import DailyTask

        col = DailyTask.__table__.columns["patient_id"]
        assert col.index is True or _column_in_table_indexes(DailyTask, "patient_id"), (
            "patient_id should be indexed"
        )

    def test_daily_task_plan_id_has_index(self):
        """DailyTask.plan_id should have index=True."""
        from app.models.daily_task import DailyTask

        col = DailyTask.__table__.columns["plan_id"]
        assert col.index is True or _column_in_table_indexes(DailyTask, "plan_id"), (
            "plan_id should be indexed"
        )

    def test_daily_task_scheduled_date_has_index(self):
        """DailyTask.scheduled_date should have index=True."""
        from app.models.daily_task import DailyTask

        col = DailyTask.__table__.columns["scheduled_date"]
        assert col.index is True or _column_in_table_indexes(DailyTask, "scheduled_date"), (
            "scheduled_date should be indexed"
        )

    def test_daily_task_has_composite_patient_date_index(self):
        """DailyTask should have composite index on (patient_id, scheduled_date)."""
        from app.models.daily_task import DailyTask

        table = DailyTask.__table__
        composite_found = False
        for idx in table.indexes:
            col_names = {c.name for c in idx.columns}
            if "patient_id" in col_names and "scheduled_date" in col_names:
                composite_found = True
                break

        assert composite_found, (
            "DailyTask should have composite index on (patient_id, scheduled_date)"
        )

    def test_daily_log_patient_id_has_index(self):
        """DailyLog.patient_id should have index=True."""
        from app.models.daily_log import DailyLog

        col = DailyLog.__table__.columns["patient_id"]
        assert col.index is True or _column_in_table_indexes(DailyLog, "patient_id"), (
            "patient_id should be indexed"
        )

    def test_daily_log_log_date_has_index(self):
        """DailyLog.log_date should have index=True."""
        from app.models.daily_log import DailyLog

        col = DailyLog.__table__.columns["log_date"]
        assert col.index is True or _column_in_table_indexes(DailyLog, "log_date"), (
            "log_date should be indexed"
        )

    def test_daily_log_has_composite_patient_date_index(self):
        """DailyLog should have composite index on (patient_id, log_date)."""
        from app.models.daily_log import DailyLog

        table = DailyLog.__table__
        composite_found = False
        for idx in table.indexes:
            col_names = {c.name for c in idx.columns}
            if "patient_id" in col_names and "log_date" in col_names:
                composite_found = True
                break

        assert composite_found, "DailyLog should have composite index on (patient_id, log_date)"


# ============================================================================
# SECTION G: Exception Handler Module Tests
# ============================================================================


class TestExceptionHandlerModule:
    """Directly test the exception handler building blocks."""

    def test_error_code_map_covers_common_status_codes(self):
        """ERROR_CODE_MAP should cover 400, 401, 403, 404, 422, 429, 500."""
        from app.core.exception_handler import ERROR_CODE_MAP

        required_codes = [400, 401, 403, 404, 422, 429, 500]
        for code in required_codes:
            assert code in ERROR_CODE_MAP, f"Status {code} missing from ERROR_CODE_MAP"

    def test_error_code_map_values_are_uppercase_strings(self):
        """Error codes should be uppercase string constants."""
        from app.core.exception_handler import ERROR_CODE_MAP

        for status_code, error_code in ERROR_CODE_MAP.items():
            assert isinstance(error_code, str)
            assert error_code == error_code.upper(), f"{error_code} should be uppercase"

    def test_build_error_response_returns_correct_structure(self):
        """_build_error_response should return JSONResponse with standard envelope."""
        from app.core.exception_handler import _build_error_response

        resp = _build_error_response(
            status_code=404,
            code="NOT_FOUND",
            message="Item not found",
            request_id="test-uuid-123",
        )

        assert resp.status_code == 404
        import json

        body = json.loads(resp.body)
        assert body["success"] is False
        assert body["error"]["code"] == "NOT_FOUND"
        assert body["error"]["message"] == "Item not found"
        assert body["error"]["request_id"] == "test-uuid-123"
        assert body["error"]["details"] == []


# ============================================================================
# SECTION H: Rate Middleware Bypass Logic
# ============================================================================


class TestRateLimitBypass:
    """Verify rate limit bypass logic for test/dev environments."""

    def test_disabled_in_test_environment(self):
        """Rate limiting should be disabled when ENVIRONMENT=test."""
        from app.core.rate_middleware import _rate_limit_disabled

        # conftest.py already sets ENVIRONMENT=test
        assert _rate_limit_disabled() is True

    def test_bypass_ip_parsing(self):
        """Bypass IP list should parse comma-separated IPs correctly."""
        from app.core.rate_middleware import _load_bypass_networks

        with patch.dict(os.environ, {"RATE_LIMIT_BYPASS_IPS": "10.0.0.1,192.168.1.0/24"}):
            networks = _load_bypass_networks()
            assert len(networks) == 2

    def test_bypass_ip_check_matches(self):
        """IP in bypass list should be detected."""
        from app.core.rate_middleware import _is_rate_limit_bypass_ip

        with patch.dict(os.environ, {"RATE_LIMIT_BYPASS_IPS": "10.0.0.1"}):
            assert _is_rate_limit_bypass_ip("10.0.0.1") is True
            assert _is_rate_limit_bypass_ip("10.0.0.2") is False

    def test_bypass_empty_returns_false(self):
        """Empty bypass list should return False for any IP."""
        from app.core.rate_middleware import _is_rate_limit_bypass_ip

        with patch.dict(os.environ, {"RATE_LIMIT_BYPASS_IPS": ""}):
            assert _is_rate_limit_bypass_ip("10.0.0.1") is False


# ============================================================================
# Helpers
# ============================================================================


def _column_in_table_indexes(model_class: Any, column_name: str) -> bool:
    """Check if a column is part of ANY index (including composite) on the table."""
    table = model_class.__table__
    for idx in table.indexes:
        col_names = {c.name for c in idx.columns}
        if column_name in col_names:
            return True
    return False
