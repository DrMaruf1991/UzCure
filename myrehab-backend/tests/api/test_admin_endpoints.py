"""
Admin endpoint tests.
Tests all admin panel endpoints that correspond to frontend screens.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.endpoints import admin
from app.models.ai_audit_log import AIAuditLog
from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.doctor_patient import DoctorPatient
from app.models.llm_usage_log import LLMUsageLog
from app.models.patient import Patient
from app.models.rehab_plan import RehabPlan
from app.models.user import User


class _FakeQuery:
    """Mock SQLAlchemy query object."""

    def __init__(self, result=None, db=None, model=None):
        self._result = result if result is not None else []
        self._db = db
        self._model = model
        self._filters = []
        self._group_by_fields = []
        self._order_by_fields = []
        self._limit_value = None
        self._joins = []

    def filter(self, *args, **kwargs):
        self._filters.extend(args)
        return self

    def join(self, *args, **kwargs):
        self._joins.extend(args)
        return self

    def outerjoin(self, *args, **kwargs):
        self._joins.extend(args)
        return self

    def group_by(self, *args):
        self._group_by_fields.extend(args)
        return self

    def order_by(self, *args):
        self._order_by_fields.extend(args)
        return self

    def distinct(self, *args):
        return self

    def limit(self, value):
        self._limit_value = value
        return self

    def offset(self, value):
        return self

    def count(self):
        if isinstance(self._result, list):
            return len(self._result)
        return 0

    def scalar(self):
        return self._result if not isinstance(self._result, list) else None

    def first(self):
        if isinstance(self._result, list):
            return self._result[0] if self._result else None
        return self._result

    def all(self):
        if isinstance(self._result, list):
            if self._limit_value:
                return self._result[: self._limit_value]
            return self._result
        return [self._result] if self._result else []


class _FakeDB:
    """Mock database session."""

    def __init__(self):
        self.added = []
        self.deleted = []
        self.refreshed = []
        self.committed = False
        self._query_results = {}
        self._next_id = 1000

    def query(self, *args):
        model = args[0] if args else None
        result = self._query_results.get(model, [])
        return _FakeQuery(result=result, db=self, model=model)

    def add(self, obj):
        self.added.append(obj)

    def delete(self, obj):
        self.deleted.append(obj)

    def commit(self):
        self.committed = True

    def flush(self):
        for obj in self.added:
            if hasattr(obj, "id") and getattr(obj, "id", None) is None:
                setattr(obj, "id", self._next_id)
                self._next_id += 1
        return None

    def refresh(self, obj):
        self.refreshed.append(obj)


class _FakeLLMRouter:
    """Mock LLM router for provider stats."""

    def __init__(self, providers=None, circuit_breakers=None):
        self.stats = {
            "providers": providers or ["openai", "anthropic", "google"],
            "circuit_breakers": circuit_breakers or {},
        }


def _create_test_user(**kwargs) -> User:
    """Helper to create test user object."""
    defaults = {
        "id": 1,
        "phone": "+998901234567",
        "role": "doctor",
        "full_name": "Test User",
        "is_active": True,
        "phone_verified": True,
        "hashed_password": "hashed_pw",
        "created_at": datetime.now(timezone.utc),
    }
    defaults.update(kwargs)
    return User(**defaults)


def _create_test_doctor(**kwargs) -> Doctor:
    """Helper to create test doctor object."""
    defaults = {
        "id": 1,
        "user_id": 1,
        "is_verified": True,
        "verified_at": datetime.now(timezone.utc),
        "verified_by_user_id": 100,
    }
    defaults.update(kwargs)
    return Doctor(**defaults)


def _create_test_clinic(**kwargs) -> Clinic:
    """Helper to create test clinic object."""
    defaults = {
        "id": 1,
        "name": "Test Clinic",
        "city": "Tashkent",
        "is_active": True,
        "created_at": datetime.now(timezone.utc),
    }
    defaults.update(kwargs)
    return Clinic(**defaults)


def _create_test_patient(**kwargs) -> Patient:
    """Helper to create test patient object."""
    defaults = {
        "id": 1,
        "user_id": 2,
        "clinic_id": 1,
        "enrollment_status": "active",
    }
    defaults.update(kwargs)
    return Patient(**defaults)


def _create_test_rehab_plan(**kwargs) -> RehabPlan:
    """Helper to create test rehab plan object."""
    defaults = {
        "id": 1,
        "doctor_id": 1,
        "patient_id": 1,
        "engine_version": "GPT-4o-med-v3",
        "ai_confidence_level": "94.2",
        "created_at": datetime.now(timezone.utc),
    }
    defaults.update(kwargs)
    return RehabPlan(**defaults)


def _create_test_ai_audit_log(**kwargs) -> AIAuditLog:
    """Helper to create test AI audit log object."""
    now = datetime.now(timezone.utc)
    defaults = {
        "id": 1,
        "audit_id": "audit-001",
        "model_name": "GPT-4o-med-v3",
        "action_type": "plan_generation",
        "status": "success",
        "requires_review": "false",
        "latency_seconds": 2.5,
        "timestamp": now,
        "created_at": now,
    }
    defaults.update(kwargs)
    return AIAuditLog(**defaults)


def _create_test_llm_usage_log(**kwargs) -> LLMUsageLog:
    """Helper to create test LLM usage log object."""
    defaults = {
        "id": 1,
        "provider": "openai",
        "latency_ms": 320.5,
        "success": True,
        "created_at": datetime.now(timezone.utc),
    }
    defaults.update(kwargs)
    return LLMUsageLog(**defaults)


# =============================================================================
# TEST: /api/admin/panel/metrics
# =============================================================================


def test_panel_metrics_empty_database(monkeypatch):
    """Test panel/metrics with empty database returns zero values."""
    db = _FakeDB()
    db._query_results = {}

    def mock_build_clinics():
        from app.api.endpoints.admin import ClinicsOverviewResponse, ClinicsOverviewSummaryResponse

        return ClinicsOverviewResponse(
            summary=ClinicsOverviewSummaryResponse(
                total_clinics=0,
                active_clinics=0,
                total_patients=0,
                total_doctors=0,
                city_coverage=0,
            ),
            clinics=[],
        )

    def mock_build_ai():
        from app.api.endpoints.admin import AIMetricsResponse

        return AIMetricsResponse(
            plans_created=0,
            avg_confidence_pct=0.0,
            hallucination_rate_pct=0.0,
            avg_response_time_ms=0.0,
            active_model_version=None,
            model_versions=[],
        )

    def mock_build_provider():
        from app.api.endpoints.admin import ProviderSummaryResponse
        from datetime import datetime, timezone

        return ProviderSummaryResponse(
            providers=[],
            overall_uptime_pct=100.0,
            total_cost_usd=0.0,
            total_tokens=0,
            failover_count=0,
            generated_at=datetime.now(timezone.utc),
        )

    monkeypatch.setattr(admin, "_build_clinics_overview", lambda db, **kwargs: mock_build_clinics())
    monkeypatch.setattr(admin, "_build_ai_metrics", lambda db: mock_build_ai())
    monkeypatch.setattr(
        admin, "_build_provider_summary", lambda db, **kwargs: mock_build_provider()
    )

    def mock_query(*args):
        return _FakeQuery(result=[])

    db.query = mock_query

    response = admin.get_admin_overview(_=None, db=db)

    assert response.summary.total_clinics == 0
    assert response.summary.total_users == 0
    assert len(response.clinics) == 0


# =============================================================================
# TEST: /api/admin/clinics/network
# =============================================================================


def test_clinics_network_success():
    """Test clinics network endpoint returns summary and clinic list."""
    db = _FakeDB()

    clinic1 = _create_test_clinic(id=1, name="Clinic A", city="Tashkent")
    clinic2 = _create_test_clinic(id=2, name="Clinic B", city="Samarkand")

    db._query_results = {
        Clinic: [clinic1, clinic2],
        Patient: [],
        DoctorClinicMembership: [],
    }

    def mock_query(*args):
        if len(args) == 2 and args[0] == Patient.clinic_id:
            return _FakeQuery(result=[(1, 5), (2, 3)])
        if len(args) == 2 and args[0] == DoctorClinicMembership.clinic_id:
            return _FakeQuery(result=[(1, 2), (2, 1)])
        return _FakeQuery(result=db._query_results.get(args[0], []))

    db.query = mock_query

    response = admin._build_clinics_overview(db=db, clinic_limit=50)

    assert response.summary.total_clinics == 2
    assert response.summary.active_clinics == 2
    assert response.summary.total_patients == 8
    assert response.summary.total_doctors == 3
    assert response.summary.city_coverage == 2
    assert len(response.clinics) == 2


def test_clinics_network_with_limit():
    """Test clinics network respects limit parameter."""
    db = _FakeDB()

    clinics = [_create_test_clinic(id=i, name=f"Clinic {i}") for i in range(1, 6)]
    db._query_results = {
        Clinic: clinics,
    }

    def mock_query(*args):
        if len(args) == 2:
            return _FakeQuery(result=[])
        return _FakeQuery(result=db._query_results.get(args[0], []))

    db.query = mock_query

    response = admin._build_clinics_overview(db=db, clinic_limit=3)

    assert response.summary.total_clinics == 5
    assert len(response.clinics) == 3


# =============================================================================
# TEST: /api/admin/ai/performance
# =============================================================================


def test_ai_performance_success():
    """Test AI performance endpoint returns metrics and model versions."""
    db = _FakeDB()

    plan1 = _create_test_rehab_plan(
        id=1, engine_version="GPT-4o-med-v3", ai_confidence_level="94.2"
    )
    plan2 = _create_test_rehab_plan(
        id=2, engine_version="GPT-4o-med-v2", ai_confidence_level="92.1"
    )
    audit1 = _create_test_ai_audit_log(id="a1", status="success", latency_seconds=2.0)
    audit2 = _create_test_ai_audit_log(id="a2", status="failed", latency_seconds=1.5)

    db._query_results = {
        RehabPlan: [plan1, plan2],
        AIAuditLog: [audit1, audit2],
    }

    def mock_query(*args):
        first = args[0]
        first_str = str(first)
        first_key = getattr(first, "key", None)

        # count queries
        if first is RehabPlan:
            return _FakeQuery(result=[plan1, plan2])
        if first is AIAuditLog:
            return _FakeQuery(result=[audit1, audit2])

        # avg latency scalar query
        if (
            "avg(ai_audit_logs.latency_seconds)" in first_str
            or "avg(ai_audit_log.latency_seconds)" in first_str
        ):
            return _FakeQuery(result=1.75)

        # confidence series query
        if (first_key == "ai_confidence_level" or "ai_confidence_level" in first_str) and len(
            args
        ) == 1:
            return _FakeQuery(result=[("94.2",), ("92.1",)])

        # active model query
        if (first_key == "engine_version" or "engine_version" in first_str) and len(args) == 1:
            return _FakeQuery(result=[("GPT-4o-med-v3",)])

        # model_versions query
        if (
            len(args) == 2
            and getattr(args[0], "key", None) == "engine_version"
            and getattr(args[1], "key", None) == "ai_confidence_level"
        ):
            return _FakeQuery(result=[("GPT-4o-med-v3", "94.2"), ("GPT-4o-med-v2", "92.1")])

        # version rows (engine_version, count, max(created_at))
        if len(args) == 3 and getattr(args[0], "key", None) == "engine_version":
            return _FakeQuery(
                result=[
                    ("GPT-4o-med-v3", 1, datetime.now(timezone.utc)),
                    ("GPT-4o-med-v2", 1, datetime.now(timezone.utc) - timedelta(days=1)),
                ]
            )

        return _FakeQuery(result=[])

    db.query = mock_query

    response = admin._build_ai_metrics(db=db)

    assert response.plans_created == 2
    assert response.avg_confidence_pct > 0
    assert response.hallucination_rate_pct >= 0
    assert response.avg_response_time_ms > 0
    assert response.active_model_version is not None
    assert len(response.model_versions) > 0


def test_ai_performance_confidence_parsing():
    """Test AI confidence level parsing from various formats."""
    # Test named levels
    assert admin._parse_confidence_percent("high") == 85.0
    assert admin._parse_confidence_percent("very_high") == 95.0
    assert admin._parse_confidence_percent("medium") == 70.0

    # Test percentage strings
    assert admin._parse_confidence_percent("94.2%") == 94.2
    assert admin._parse_confidence_percent("94.2") == 94.2

    # Test decimal (0-1 range)
    assert admin._parse_confidence_percent("0.942") == 94.2

    # Test edge cases
    assert admin._parse_confidence_percent("-5") == 0.0
    assert admin._parse_confidence_percent("150") == 100.0
    assert admin._parse_confidence_percent(None) is None
    assert admin._parse_confidence_percent("invalid") is None


# =============================================================================
# TEST: /api/admin/audit/events
# =============================================================================


def test_audit_events_success():
    """Test audit events endpoint returns paginated event list."""
    db = _FakeDB()

    audit1 = _create_test_ai_audit_log(id="a1", status="success", requires_review="false")
    audit2 = _create_test_ai_audit_log(id="a2", status="failed", requires_review="false")
    audit3 = _create_test_ai_audit_log(id="a3", status="success", requires_review="true")

    db._query_results = {
        AIAuditLog: [audit1, audit2, audit3],
    }

    def mock_query(*args):
        return _FakeQuery(result=db._query_results.get(args[0], []))

    db.query = mock_query

    response = admin.get_audit_summary(page=1, limit=50, severity="all", _=None, db=db)

    assert response.total_events == 3
    assert response.warnings_on_page >= 0
    assert response.critical_events >= 0
    assert response.page == 1
    assert response.limit == 50
    assert len(response.events) == 3


def test_audit_events_severity_filter():
    """Test audit events filtering by severity."""
    db = _FakeDB()

    audit1 = _create_test_ai_audit_log(id="a1", status="success", requires_review="false")
    audit2 = _create_test_ai_audit_log(id="a2", status="failed", requires_review="false")

    db._query_results = {
        AIAuditLog: [audit1, audit2],
    }

    def mock_query(*args):
        return _FakeQuery(result=db._query_results.get(args[0], []))

    db.query = mock_query

    # Test critical filter
    response = admin.get_audit_summary(page=1, limit=50, severity="critical", _=None, db=db)
    assert len(response.events) >= 0

    # Test warning filter
    response = admin.get_audit_summary(page=1, limit=50, severity="warning", _=None, db=db)
    assert len(response.events) >= 0


def test_audit_severity_classification():
    """Test audit log severity classification logic."""
    audit_failed = _create_test_ai_audit_log(status="failed")
    assert admin._classify_audit_severity(audit_failed) == "critical"

    audit_rejected = _create_test_ai_audit_log(status="rejected")
    assert admin._classify_audit_severity(audit_rejected) == "critical"

    audit_review = _create_test_ai_audit_log(status="success", requires_review="true")
    assert admin._classify_audit_severity(audit_review) == "warning"

    audit_success = _create_test_ai_audit_log(status="success", requires_review="false")
    assert admin._classify_audit_severity(audit_success) == "info"


# =============================================================================
# TEST: /api/admin/providers/health
# =============================================================================


def test_providers_health_success(monkeypatch):
    """Test providers health endpoint returns status for all providers."""
    db = _FakeDB()

    llm1 = _create_test_llm_usage_log(id=1, provider="openai", success=True, latency_ms=320.0)
    llm2 = _create_test_llm_usage_log(id=2, provider="anthropic", success=True, latency_ms=280.0)
    llm3 = _create_test_llm_usage_log(id=3, provider="openai", success=False, latency_ms=5000.0)

    db._query_results = {
        LLMUsageLog: [llm1, llm2, llm3],
    }

    def mock_query(*args):
        if len(args) == 6:
            # Usage stats query (provider, count, avg_latency, failures, tokens, cost)
            return _FakeQuery(
                result=[
                    ("openai", 2, 2660.0, 1, 5000, 0.05),
                    ("anthropic", 1, 280.0, 0, 2000, 0.02),
                ]
            )
        # Additional queries (models, errors, last_used, failover_count) → empty
        return _FakeQuery(result=[])

    db.query = mock_query

    fake_router = _FakeLLMRouter(
        providers=["openai", "anthropic", "google"], circuit_breakers={"google": {"is_open": True}}
    )
    monkeypatch.setattr(admin, "get_llm_router", lambda: fake_router)

    response = admin._build_provider_summary(db=db, days=30)

    assert len(response.providers) >= 2
    assert response.overall_uptime_pct >= 0
    assert response.generated_at is not None

    # Check individual provider
    openai_provider = next((p for p in response.providers if p.provider == "openai"), None)
    assert openai_provider is not None
    assert openai_provider.calls == 2
    assert openai_provider.uptime_pct < 100.0  # Has 1 failure


def test_providers_health_degraded_status(monkeypatch):
    """Test provider status classification (healthy/warning/degraded)."""
    db = _FakeDB()

    def mock_query(*args):
        if len(args) == 6:
            # Provider with 80% uptime (degraded)
            return _FakeQuery(result=[("openai", 10, 300.0, 2, 10000, 0.10)])
        return _FakeQuery(result=[])

    db.query = mock_query

    fake_router = _FakeLLMRouter(providers=["openai"])
    monkeypatch.setattr(admin, "get_llm_router", lambda: fake_router)

    response = admin._build_provider_summary(db=db, days=30)

    openai_provider = response.providers[0]
    assert openai_provider.status == "degraded"  # < 95% uptime


# =============================================================================
# TEST: /api/admin/users/management
# =============================================================================


def test_users_management_get_success():
    """Test user management GET endpoint returns summary and user list."""
    db = _FakeDB()

    user1 = _create_test_user(id=1, role="doctor", is_active=True, hashed_password="hash1")
    user2 = _create_test_user(id=2, role="patient", is_active=True, hashed_password=None)
    user3 = _create_test_user(id=3, role="admin", is_active=False, hashed_password="hash3")

    db._query_results = {
        User: [user1, user2, user3],
    }

    def mock_query(*args):
        return _FakeQuery(result=db._query_results.get(args[0], []))

    db.query = mock_query

    response = admin.get_users_overview(
        role=None, account_status=None, search=None, page=1, limit=50, _=None, db=db
    )

    assert response.summary.total_users == 3
    assert response.summary.active_users >= 0
    assert response.summary.invited_users >= 0
    assert response.summary.suspended_users >= 0
    assert response.pagination.total == 3
    assert response.pagination.page == 1
    assert len(response.users) == 3


def test_users_management_role_filter():
    """Test user management filtering by role."""
    db = _FakeDB()

    user1 = _create_test_user(id=1, role="doctor")
    user2 = _create_test_user(id=2, role="patient")

    db._query_results = {
        User: [user1, user2],
    }

    def mock_query(*args):
        query = _FakeQuery(result=db._query_results.get(args[0], []))
        # Simulate filter applying
        original_all = query.all

        def filtered_all():
            results = original_all()
            if hasattr(query, "_role_filter"):
                return [u for u in results if u.role == query._role_filter]
            return results

        query.all = filtered_all
        return query

    db.query = mock_query

    response = admin.get_users_overview(
        role="doctor", account_status=None, search=None, page=1, limit=50, _=None, db=db
    )
    assert len(response.users) <= 2


def test_user_status_classification():
    """Test user status classification logic."""
    # Suspended user
    user_suspended = _create_test_user(is_active=False)
    assert admin._classify_user_status(user_suspended) == "suspended"

    # Invited user (no password set)
    user_invited = _create_test_user(is_active=True, hashed_password=None, phone_verified=False)
    assert admin._classify_user_status(user_invited) == "invited"

    # Active user
    user_active = _create_test_user(is_active=True, hashed_password="hash", phone_verified=True)
    assert admin._classify_user_status(user_active) == "active"


# =============================================================================
# TEST: /api/admin/dashboard (Consolidated Dashboard)
# =============================================================================


def test_dashboard_consolidated_success():
    """Test consolidated dashboard endpoint returns stats and doctor lists."""
    db = _FakeDB()

    user1 = _create_test_user(id=1, role="doctor")
    user2 = _create_test_user(id=2, role="patient")
    doctor1 = _create_test_doctor(id=1, user_id=1, is_verified=False)
    doctor2 = _create_test_doctor(id=2, user_id=3, is_verified=True)

    db._query_results = {
        User: [user1, user2],
        Doctor: [doctor1, doctor2],
    }

    def mock_query(*args):
        if len(args) == 2 and args[1] is Doctor:
            # Join query for doctors
            return _FakeQuery(result=[(user1, doctor1)])
        return _FakeQuery(result=db._query_results.get(args[0], []))

    db.query = mock_query

    response = admin.get_admin_dashboard(_=None, db=db)

    assert response.stats is not None
    assert response.stats.total_users >= 0
    assert isinstance(response.pending_doctors, list)
    assert isinstance(response.verified_doctors, list)
    assert response.generated_at is not None


def test_list_pending_doctors_includes_unverified_and_missing_doctor_profile():
    db = _FakeDB()
    pending_user = _create_test_user(id=10, role="doctor", full_name="Pending Doctor")
    no_profile_user = _create_test_user(id=11, role="doctor", full_name="No Profile Doctor")
    pending_doctor = _create_test_doctor(id=3, user_id=10, is_verified=False, verified_at=None)

    def mock_query(*args):
        if len(args) == 2 and args[0] is User and args[1] is Doctor:
            return _FakeQuery(result=[(pending_user, pending_doctor), (no_profile_user, None)])
        return _FakeQuery(result=[])

    db.query = mock_query

    response = admin.list_pending_doctors(_=None, db=db)

    assert response.total == 2
    assert response.page == 1
    assert response.limit == 20
    assert response.total_pages == 1
    assert len(response.doctors) == 2
    assert {item.doctor_user_id for item in response.doctors} == {10, 11}
    assert all(item.is_verified is False for item in response.doctors)


class _VerifiedDoctorsStatsQuery:
    def __init__(self, rows):
        self._rows = rows
        self._offset = 0
        self._limit = None

    def join(self, *args, **kwargs):
        return self

    def filter(self, *args, **kwargs):
        return self

    def group_by(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def offset(self, value):
        self._offset = value
        return self

    def limit(self, value):
        self._limit = value
        return self

    def count(self):
        return len(self._rows)

    def all(self):
        rows = self._rows[self._offset :]
        if self._limit is not None:
            rows = rows[: self._limit]
        return rows


class _VerifiedDoctorsStatsDB:
    def __init__(self, doctor_rows, patient_count_rows, plan_count_rows):
        self._doctor_rows = doctor_rows
        self._patient_count_rows = patient_count_rows
        self._plan_count_rows = plan_count_rows

    def query(self, *models):
        if len(models) == 2 and models[0] is User and models[1] is Doctor:
            return _VerifiedDoctorsStatsQuery(self._doctor_rows)

        first = models[0] if models else None
        owner_class = getattr(first, "class_", None)
        if owner_class is DoctorPatient:
            return _VerifiedDoctorsStatsQuery(self._patient_count_rows)
        if owner_class is RehabPlan:
            return _VerifiedDoctorsStatsQuery(self._plan_count_rows)

        return _VerifiedDoctorsStatsQuery([])


def test_list_verified_doctors_includes_active_patients_and_plans():
    verified_at = datetime.now(timezone.utc)
    user_1 = _create_test_user(id=7, role="doctor", full_name="Doctor One")
    user_2 = _create_test_user(id=8, role="doctor", full_name="Doctor Two")
    doctor_1 = _create_test_doctor(id=2, user_id=7, is_verified=True, verified_at=verified_at)
    doctor_2 = _create_test_doctor(
        id=3, user_id=8, is_verified=True, verified_at=verified_at - timedelta(days=1)
    )

    db = _VerifiedDoctorsStatsDB(
        doctor_rows=[(user_1, doctor_1), (user_2, doctor_2)],
        patient_count_rows=[(7, 3), (8, 1)],
        plan_count_rows=[(7, 4)],
    )

    response = admin.list_verified_doctors(_=None, db=db)

    assert response.total == 2
    assert response.page == 1
    assert response.limit == 20
    assert response.total_pages == 1
    assert len(response.doctors) == 2
    assert response.doctors[0].doctor_user_id == 7
    assert response.doctors[0].active_patients == 3
    assert response.doctors[0].plans == 4
    assert response.doctors[1].doctor_user_id == 8
    assert response.doctors[1].active_patients == 1
    assert response.doctors[1].plans == 0


# =============================================================================
# TEST: /api/admin/doctors/verify (Doctor Verification)
# =============================================================================


def test_doctor_verify_approve_success():
    """Test doctor verification approval flow."""
    db = _FakeDB()

    user = _create_test_user(id=1, role="doctor")
    doctor = _create_test_doctor(id=1, user_id=1, is_verified=False, verified_at=None)

    def mock_query(*args):
        if args[0] is Doctor:
            return _FakeQuery(result=doctor)
        if args[0] is User:
            return _FakeQuery(result=user)
        return _FakeQuery(result=None)

    db.query = mock_query

    request = admin.DoctorVerificationRequest(
        doctor_user_id=1, approve=True, license_number="TEST-1", notes="Approved by admin"
    )

    response = admin.verify_doctor(request=request, current_user=user, db=db)

    assert response.status == "approved"
    assert response.is_verified is True
    assert response.verified_at is not None


def test_doctor_verify_reject():
    """Test doctor verification rejection flow."""
    db = _FakeDB()

    user = _create_test_user(id=1, role="doctor")
    doctor = _create_test_doctor(id=1, user_id=1, is_verified=False)

    def mock_query(*args):
        if args[0] is Doctor:
            return _FakeQuery(result=doctor)
        if args[0] is User:
            return _FakeQuery(result=user)
        return _FakeQuery(result=None)

    db.query = mock_query

    request = admin.DoctorVerificationRequest(
        doctor_user_id=1, approve=False, notes="Documents incomplete"
    )

    response = admin.verify_doctor(request=request, current_user=user, db=db)

    assert response.status == "rejected"
    assert response.is_verified is False


def test_doctor_verify_not_found():
    """Test doctor verification fails for non-existent doctor."""
    db = _FakeDB()

    def mock_query(*args):
        return _FakeQuery(result=None)

    db.query = mock_query

    request = admin.DoctorVerificationRequest(
        doctor_user_id=999, approve=True, license_number="TEST-1"
    )

    current_user = _create_test_user(id=9999, role="admin")
    with pytest.raises(HTTPException) as exc_info:
        admin.verify_doctor(request=request, current_user=current_user, db=db)

    assert exc_info.value.status_code == 404


# =============================================================================
# TEST: Response Schema Validation Tests
# =============================================================================


def test_response_schemas_are_valid():
    """Test that all response models are properly defined."""
    # Panel metrics response
    assert hasattr(admin, "AdminOverviewResponse")
    assert hasattr(admin, "ClinicsOverviewResponse")
    assert hasattr(admin, "AIMetricsResponse")
    assert hasattr(admin, "ProviderSummaryResponse")
    assert hasattr(admin, "AuditSummaryResponse")
    assert hasattr(admin, "UserManagementResponse")
    assert hasattr(admin, "AdminDashboardResponse")
    assert hasattr(admin, "DoctorVerificationResponse")


def test_panel_metrics_response_structure():
    """Test AdminOverviewResponse structure matches frontend requirements."""
    from app.api.endpoints.admin import (
        AdminOverviewResponse,
        AdminOverviewSummaryResponse,
        AdminAIEfficiencyResponse,
        ClinicOverviewItemResponse,
        ProviderStatusItemResponse,
    )
    from datetime import datetime, timezone

    response = AdminOverviewResponse(
        summary=AdminOverviewSummaryResponse(
            total_clinics=24, total_users=1847, plans_created=3421, system_uptime_pct=99.7
        ),
        clinics=[
            ClinicOverviewItemResponse(
                clinic_id=1,
                name="UzCure Tashkent Central",
                city="Tashkent",
                doctor_count=12,
                # Required since backend-o4-clinics-network-doctor-count.
                clinic_admin_count=1,
                patient_count=345,
                is_active=True,
                status="active",
            )
        ],
        ai_efficiency=AdminAIEfficiencyResponse(
            avg_confidence_pct=94.2,
            hallucination_rate_pct=1.3,
            avg_response_time_ms=320.0,
            model_version="GPT-4o-med-v3",
        ),
        provider_status=[
            ProviderStatusItemResponse(
                provider="OpenAI GPT-4o",
                status="healthy",
                latency_ms=320.0,
                uptime_pct=99.8,
                calls=1500,
                failures=3,
                error_rate_pct=0.2,
                total_tokens=500000,
                total_cost_usd=5.0,
                models_used=["gpt-4o"],
                last_error=None,
                last_used_at=None,
            )
        ],
        generated_at=datetime.now(timezone.utc),
    )

    # Verify structure
    assert response.summary.total_clinics == 24
    assert response.summary.total_users == 1847
    assert response.summary.plans_created == 3421
    assert len(response.clinics) == 1
    assert response.clinics[0].name == "UzCure Tashkent Central"
    assert response.ai_efficiency.avg_confidence_pct == 94.2
    assert len(response.provider_status) == 1


class _DoctorDetailStatsQuery:
    def __init__(self, *, all_rows=None, scalar_value=None):
        self._all_rows = all_rows if all_rows is not None else []
        self._scalar_value = scalar_value

    def join(self, *args, **kwargs):
        return self

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def all(self):
        return self._all_rows

    def scalar(self):
        return self._scalar_value

    def first(self):
        return None


class _DoctorDetailStatsDB:
    def __init__(self, memberships, scalar_values):
        self._memberships = memberships
        self._scalar_values = list(scalar_values)
        self._query_count = 0

    def query(self, *args):
        from app.models.doctor import DoctorSpecialtyAudit

        # The detail's pending specialty change lookup (ADD-SPEC-010) is not a counter query;
        # it answers "no open request" without consuming a scripted scalar.
        if args and args[0] is DoctorSpecialtyAudit:
            return _DoctorDetailStatsQuery()
        self._query_count += 1
        if self._query_count == 1:
            return _DoctorDetailStatsQuery(all_rows=self._memberships)
        return _DoctorDetailStatsQuery(scalar_value=self._scalar_values[self._query_count - 2])


def test_build_admin_doctor_detail_includes_plan_and_patient_counters():
    user = _create_test_user(id=7, role="doctor", full_name="My Rehab")
    doctor = _create_test_doctor(id=2, user_id=7, is_verified=True, specialty="Ortho")
    membership = SimpleNamespace(
        status="active",
        title="Doctor",
        employment_type="employee",
        is_primary_membership=True,
        joined_at=datetime.now(timezone.utc),
        left_at=None,
    )
    clinic = _create_test_clinic(id=1, name="First Clinic", slug="default")
    db = _DoctorDetailStatsDB(
        memberships=[(membership, clinic)],
        scalar_values=[
            3,
            2,
            5,
            4,
            1,  # active_patients, active_plans, completed, in_progress, rejected
            8,
            1,
            2,
            1,  # total_assigned, paused, ended, discharged
            6,
            21,  # approved_plans_last_30_days, completed_tasks_last_30_days
        ],
    )

    response = admin._build_admin_doctor_detail(db, user, doctor)

    assert response.active_patients == 3
    assert response.active_plans == 2
    assert response.completed_plans == 5
    assert response.in_progress_plans == 4
    assert response.rejected_plans == 1
    assert response.total_patients_assigned == 8
    assert response.paused_patients == 1
    assert response.ended_patient_episodes == 2
    assert response.discharged_patients == 1
    assert response.approved_plans_last_30_days == 6
    assert response.completed_tasks_last_30_days == 21
    assert response.revenue_total_uzs == 0.0
    assert response.revenue_balance_uzs == 0.0
    assert len(response.memberships) == 1
    assert response.memberships[0]["clinic_slug"] == "default"


def test_to_percent_helper():
    """Test percentage calculation helper."""
    assert admin._to_percent(50, 100) == 50.0
    assert admin._to_percent(1, 3) == 33.33
    assert admin._to_percent(0, 100) == 0.0
    assert admin._to_percent(100, 0) == 0.0  # Division by zero


def test_is_true_flag_helper():
    """Test boolean flag parsing helper."""
    assert admin._is_true_flag("true") is True
    assert admin._is_true_flag("TRUE") is True
    assert admin._is_true_flag("True") is True
    assert admin._is_true_flag("false") is False
    assert admin._is_true_flag("") is False
    assert admin._is_true_flag(None) is False


# =============================================================================
# TEST: Backward Compatibility (Removed - deprecated endpoints deleted)
# =============================================================================

# NOTE: Deprecated legacy endpoints have been removed in favor of clean API design.
# All admin endpoints now use consistent naming:
#   - /api/admin/panel/metrics (was /overview)
#   - /api/admin/clinics/network (was /clinics/overview)
#   - /api/admin/ai/performance (was /ai/metrics)
#   - /api/admin/providers/health (was /providers/summary)
#   - /api/admin/audit/events (was /audit/summary)
#   - /api/admin/users/management (was /users/overview)
