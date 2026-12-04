"""
Integration tests for admin endpoints.
Uses sqlite with narrowed table creation + dependency overrides
so tests run under regular pytest locally.
"""

from types import SimpleNamespace

import pytest
from app.api.deps import get_current_user
from app.core.security import get_password_hash
from app.db.database import get_db
from app.main import app
from app.models.ai_audit_log import AIAuditLog
from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.doctor_review import DoctorReview
from app.models.llm_usage_log import LLMUsageLog
from app.models.patient import Patient
from app.models.password_setup_token import PasswordSetupToken
from app.models.pending_registration import PendingRegistration
from app.models.rehab_plan import RehabPlan
from app.models.sms_job import SMSJob
from app.models.user import User
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from tests.fixture_schema import create_tables, drop_tables

# Setup test database
TEST_DATABASE_URL = "sqlite://"
engine = create_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


@pytest.fixture
def db_session():
    """Create test database session."""
    tables = [
        User.__table__,
        Doctor.__table__,
        Clinic.__table__,
        Patient.__table__,
        DoctorClinicMembership.__table__,
        RehabPlan.__table__,
        AIAuditLog.__table__,
        LLMUsageLog.__table__,
        PendingRegistration.__table__,
        DoctorReview.__table__,
        PasswordSetupToken.__table__,
        SMSJob.__table__,
    ]
    create_tables(engine, tables)
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()
        drop_tables(engine, tables)


@pytest.fixture
def client(db_session, admin_user):
    """Create test client with database override."""

    def override_get_db():
        try:
            yield db_session
        finally:
            pass

    def override_current_user():
        return SimpleNamespace(
            id=admin_user.id,
            role="admin",
            is_active=True,
            phone=admin_user.phone,
            full_name=admin_user.full_name,
        )

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = override_current_user
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def admin_user(db_session):
    """Create admin user for testing."""
    user = User(
        phone="+998901111111",
        hashed_password=get_password_hash("AdminPass123"),
        role="admin",
        full_name="Admin User",
        is_active=True,
        phone_verified=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


@pytest.fixture
def auth_headers(client, admin_user, db_session):
    """Dummy headers (auth dependency is overridden in fixture)."""
    return {"Authorization": "Bearer test-token"}


# =============================================================================
# TEST: GET /api/admin/panel/metrics
# =============================================================================


def test_panel_metrics_endpoint_structure(client, auth_headers):
    """Test main dashboard returns all required sections."""
    response = client.get("/api/admin/panel/metrics", headers=auth_headers)

    assert response.status_code == 200
    data = response.json()

    # Verify all required sections exist
    assert "summary" in data
    assert "clinics" in data
    assert "ai_efficiency" in data
    assert "provider_status" in data
    assert "generated_at" in data

    # Verify summary structure
    summary = data["summary"]
    assert "total_clinics" in summary
    assert "total_users" in summary
    assert "plans_created" in summary
    assert "system_uptime_pct" in summary

    # Verify AI efficiency structure
    ai_eff = data["ai_efficiency"]
    assert "avg_confidence_pct" in ai_eff
    assert "hallucination_rate_pct" in ai_eff
    assert "avg_response_time_ms" in ai_eff
    assert "model_version" in ai_eff


# =============================================================================
# TEST: GET /api/admin/clinics/network
# =============================================================================


def test_clinics_network_endpoint_structure(client, auth_headers, db_session):
    """Test clinics network endpoint."""
    # Add a test clinic
    clinic = Clinic(name="Test Clinic", slug="test-clinic", city="Tashkent", is_active=True)
    db_session.add(clinic)
    db_session.commit()

    response = client.get("/api/admin/clinics/network?limit=50", headers=auth_headers)

    assert response.status_code == 200
    data = response.json()

    # Verify structure
    assert "summary" in data
    assert "clinics" in data

    # Verify summary fields
    summary = data["summary"]
    assert "total_clinics" in summary
    assert "active_clinics" in summary
    assert "total_patients" in summary
    assert "total_doctors" in summary
    assert "city_coverage" in summary

    # Verify clinic item structure
    if len(data["clinics"]) > 0:
        clinic_item = data["clinics"][0]
        assert "clinic_id" in clinic_item
        assert "name" in clinic_item
        assert "city" in clinic_item
        assert "doctor_count" in clinic_item
        assert "patient_count" in clinic_item
        assert "is_active" in clinic_item
        assert "status" in clinic_item


# =============================================================================
# TEST: GET /api/admin/ai/performance
# =============================================================================


def test_ai_performance_endpoint_structure(client, auth_headers):
    """Test AI performance endpoint."""
    response = client.get("/api/admin/ai/performance", headers=auth_headers)

    assert response.status_code == 200
    data = response.json()

    # Verify KPI cards
    assert "plans_created" in data
    assert "avg_confidence_pct" in data
    assert "hallucination_rate_pct" in data
    assert "avg_response_time_ms" in data
    assert "active_model_version" in data
    assert "model_versions" in data

    # Verify model versions table structure
    assert isinstance(data["model_versions"], list)
    if len(data["model_versions"]) > 0:
        version = data["model_versions"][0]
        assert "model_version" in version
        assert "status" in version
        assert "plans_created" in version
        assert "avg_confidence_pct" in version
        assert "last_used_at" in version


# =============================================================================
# TEST: GET /api/admin/audit/events
# =============================================================================


def test_audit_events_endpoint_structure(client, auth_headers):
    """Test audit events endpoint."""
    response = client.get(
        "/api/admin/audit/events?page=1&limit=50&severity=all", headers=auth_headers
    )

    assert response.status_code == 200
    data = response.json()

    # Verify cards
    assert "total_events" in data
    assert "warnings_on_page" in data
    assert "critical_events" in data

    # Verify pagination
    assert "page" in data
    assert "limit" in data
    assert "events" in data

    # Verify event structure
    assert isinstance(data["events"], list)
    if len(data["events"]) > 0:
        event = data["events"][0]
        assert "audit_id" in event
        assert "timestamp" in event
        assert "action_type" in event
        assert "status" in event
        assert "severity" in event
        assert "model_name" in event
        assert "requires_review" in event
        assert "latency_seconds" in event


def test_audit_events_severity_filters(client, auth_headers):
    """Test audit events severity filtering works."""
    for severity in ["all", "warning", "critical", "info"]:
        response = client.get(f"/api/admin/audit/events?severity={severity}", headers=auth_headers)
        assert response.status_code == 200
        data = response.json()
        assert "events" in data


# =============================================================================
# TEST: GET /api/admin/providers/health
# =============================================================================


def test_providers_health_endpoint_structure(client, auth_headers):
    """Test providers health endpoint."""
    response = client.get("/api/admin/providers/health?days=30", headers=auth_headers)

    assert response.status_code == 200
    data = response.json()

    # Verify structure
    assert "providers" in data
    assert "overall_uptime_pct" in data
    assert "generated_at" in data

    # Verify provider item structure
    assert isinstance(data["providers"], list)
    if len(data["providers"]) > 0:
        provider = data["providers"][0]
        assert "provider" in provider
        assert "status" in provider
        assert "latency_ms" in provider
        assert "uptime_pct" in provider
        assert "calls" in provider


# =============================================================================
# TEST: GET /api/admin/users/management
# =============================================================================


def test_users_management_endpoint_structure(client, auth_headers, admin_user):
    """Test user management endpoint."""
    response = client.get("/api/admin/users/management?page=1&limit=50", headers=auth_headers)

    assert response.status_code == 200
    data = response.json()

    # Verify summary cards
    assert "summary" in data
    summary = data["summary"]
    assert "total_users" in summary
    assert "active_users" in summary
    assert "invited_users" in summary
    assert "suspended_users" in summary

    # Verify user table
    assert "users" in data
    assert isinstance(data["users"], list)
    assert len(data["users"]) >= 1  # At least admin user

    # Verify user item structure. Email was removed from the user payload —
    # the platform is phone-first and the column is no longer surfaced by
    # admin endpoints.
    user = data["users"][0]
    assert "id" in user
    assert "full_name" in user
    assert "phone" in user
    assert "email" not in user
    assert "role" in user
    assert "status" in user
    assert "is_active" in user
    assert "created_at" in user


def test_users_management_role_filter(client, auth_headers):
    """Test user management role filtering."""
    response = client.get("/api/admin/users/management?role=admin", headers=auth_headers)

    assert response.status_code == 200
    data = response.json()
    assert "users" in data
    # All users should be admin role
    for user in data["users"]:
        assert user["role"] == "admin"


def test_users_management_rejects_non_admin(client, auth_headers):
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=44, role="doctor", is_active=True
    )
    response = client.get("/api/admin/users/management", headers=auth_headers)
    assert response.status_code == 403


def test_users_management_exact_search_and_status_filters(client, auth_headers, db_session):
    active = User(
        phone="+998901222222",
        full_name="Exact Search User",
        role="patient",
        is_active=True,
        phone_verified=True,
        hashed_password="hash",
    )
    suspended = User(
        phone="+998901333333",
        full_name="Suspended Search User",
        role="patient",
        is_active=False,
        phone_verified=True,
        hashed_password="hash",
    )
    db_session.add_all([active, suspended])
    db_session.commit()

    by_name = client.get(
        "/api/admin/users/management?search=Exact%20Search%20User", headers=auth_headers
    )
    assert by_name.status_code == 200
    assert [row["id"] for row in by_name.json()["users"]] == [active.id]

    by_phone = client.get(
        "/api/admin/users/management?search=%2B998901222222", headers=auth_headers
    )
    assert by_phone.status_code == 200
    assert [row["id"] for row in by_phone.json()["users"]] == [active.id]

    suspended_only = client.get(
        "/api/admin/users/management?status=suspended", headers=auth_headers
    )
    assert suspended_only.status_code == 200
    assert [row["id"] for row in suspended_only.json()["users"]] == [suspended.id]


def test_admin_cannot_deactivate_self(client, auth_headers, admin_user):
    response = client.patch(
        f"/api/admin/users/{admin_user.id}",
        headers=auth_headers,
        json={"is_active": False},
    )
    assert response.status_code == 409

    delete_response = client.delete(
        f"/api/admin/users/{admin_user.id}", headers=auth_headers
    )
    assert delete_response.status_code == 409


def test_final_active_admin_cannot_be_deactivated(client, auth_headers, admin_user, db_session):
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=999, role="admin", is_active=True
    )
    response = client.patch(
        f"/api/admin/users/{admin_user.id}",
        headers=auth_headers,
        json={"is_active": False},
    )
    assert response.status_code == 409
    db_session.refresh(admin_user)
    assert admin_user.is_active is True


def test_admin_can_deactivate_and_reactivate_another_user(
    client, auth_headers, db_session, monkeypatch
):
    user = User(
        phone="+998901444444",
        full_name="Managed User",
        role="patient",
        is_active=True,
        phone_verified=True,
        hashed_password="hash",
    )
    db_session.add(user)
    db_session.commit()
    audit_events = []
    monkeypatch.setattr(
        "app.api.endpoints.admin.record_admin_action",
        lambda _db, **event: audit_events.append(event),
    )

    deactivated = client.patch(
        f"/api/admin/users/{user.id}", headers=auth_headers, json={"is_active": False}
    )
    assert deactivated.status_code == 200
    assert deactivated.json()["is_active"] is False
    assert audit_events[-1]["actor"].role == "admin"
    assert audit_events[-1]["action"] == "update"
    assert audit_events[-1]["resource_id"] == user.id

    reactivated = client.patch(
        f"/api/admin/users/{user.id}", headers=auth_headers, json={"is_active": True}
    )
    assert reactivated.status_code == 200
    assert reactivated.json()["is_active"] is True
    assert len(audit_events) == 2


# =============================================================================
# TEST: POST /api/admin/users/management (User Creation)
# =============================================================================


@pytest.mark.parametrize("role", ["doctor", "patient"])
def test_create_user_is_closed_because_it_left_the_user_without_a_clinic(
    client, auth_headers, db_session, role
):
    """The route made a user with no clinic membership or enrollment; clinics create them now."""
    response = client.post(
        "/api/admin/users/management",
        headers=auth_headers,
        json={"first_name": "No", "last_name": "Clinic", "phone": "+998901234567", "role": role},
    )

    assert response.status_code == 410
    detail = response.json()["error"]["message"]
    assert "/api/clinic/doctors" in detail
    assert "/api/clinic/patients" in detail
    assert db_session.query(User).count() == 1  # only the admin


# =============================================================================
# TEST: GET /api/admin/dashboard (Consolidated Dashboard)
# =============================================================================


def test_dashboard_consolidated_endpoint(client, auth_headers):
    """Test consolidated dashboard endpoint."""
    response = client.get("/api/admin/dashboard", headers=auth_headers)

    assert response.status_code == 200
    data = response.json()

    # Verify structure
    assert "stats" in data
    assert "pending_doctors" in data
    assert "verified_doctors" in data
    assert "generated_at" in data

    # Verify stats
    stats = data["stats"]
    assert "total_users" in stats
    assert "total_patients" in stats
    assert "total_doctors" in stats
    assert "verified_doctors" in stats
    assert "pending_doctors" in stats
    assert "total_admins" in stats


# =============================================================================
# TEST: POST /api/admin/doctors/verify (Doctor Verification)
# =============================================================================


def test_doctor_verify_flow(client, auth_headers, db_session):
    """Test doctor verification approve/reject flow."""
    # Create a doctor user
    doctor_user = User(
        phone="+998902222222",
        hashed_password=get_password_hash("DoctorPass123"),
        role="doctor",
        full_name="Test Doctor",
        is_active=True,
        phone_verified=True,
    )
    db_session.add(doctor_user)
    db_session.commit()
    db_session.refresh(doctor_user)

    # Create doctor record
    doctor = Doctor(user_id=doctor_user.id, is_verified=False)
    db_session.add(doctor)
    db_session.commit()
    db_session.refresh(doctor)

    # Test approval
    response = client.post(
        "/api/admin/doctors/verify",
        headers=auth_headers,
        json={
            "doctor_user_id": doctor_user.id,
            "approve": True,
            "license_number": "TEST-1",
            "notes": "Approved by test",
        },
    )

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "approved"
    assert data["is_verified"] is True
    assert data["verified_at"] is not None


# =============================================================================
# TEST: Clean API Design (Deprecated endpoints removed)
# =============================================================================


def test_clean_admin_api_structure(client, auth_headers):
    """Test that admin API uses consistent, clean endpoint structure."""
    # New clean endpoint structure (deprecated endpoints removed)
    clean_endpoints = [
        "/api/admin/panel/metrics",
        "/api/admin/clinics/network",
        "/api/admin/ai/performance",
        "/api/admin/providers/health",
        "/api/admin/audit/events",
        "/api/admin/users/management",
    ]

    for endpoint in clean_endpoints:
        response = client.get(endpoint, headers=auth_headers)
        assert response.status_code == 200, f"Clean endpoint {endpoint} should work"


# =============================================================================
# TEST: Authorization & Security
# =============================================================================


def test_admin_endpoints_require_auth(client):
    """Test that admin endpoints require authentication."""
    app.dependency_overrides.pop(get_current_user, None)
    endpoints = [
        "/api/admin/panel/metrics",
        "/api/admin/clinics/network",
        "/api/admin/ai/performance",
        "/api/admin/audit/events",
        "/api/admin/providers/health",
        "/api/admin/users/management",
        "/api/admin/dashboard",
    ]

    for endpoint in endpoints:
        response = client.get(endpoint)
        assert response.status_code in (401, 403), f"Endpoint {endpoint} should require auth"
    # restore for other tests
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=999,
        role="admin",
        is_active=True,
        phone="+998900000000",
        full_name="Admin",
    )


def test_admin_endpoints_require_admin_role(client, db_session):
    """Test that admin endpoints require admin role."""
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=998,
        role="patient",
        is_active=True,
        phone="+998903333333",
        full_name="Patient",
    )
    # Create a non-admin user record for consistency
    patient_user = User(
        phone="+998903333333",
        hashed_password=get_password_hash("PatientPass123"),
        role="patient",
        full_name="Test Patient",
        is_active=True,
        phone_verified=True,
    )
    db_session.add(patient_user)
    db_session.commit()

    # Try to access admin endpoint
    response = client.get("/api/admin/panel/metrics", headers={"Authorization": "Bearer test"})
    assert response.status_code == 403  # Forbidden
