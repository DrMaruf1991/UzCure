"""
Patient Endpoints Integration Tests
====================================
Tests for patient-facing API endpoints focusing on:
- Documents endpoint (lab results)
- MDT Care Team access
- Authentication
"""

import pytest
import uuid
from typing import cast
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from datetime import datetime, timedelta, timezone

from app.main import app
from app.db.database import Base, get_db
from tests.conftest_sqlite_helper import create_all_sqlite_safe, drop_all_sqlite_safe

TEST_DATABASE_URL = "sqlite://"
engine = create_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


@pytest.fixture(scope="module", autouse=True)
def setup_db():
    create_all_sqlite_safe(engine, Base)
    yield
    drop_all_sqlite_safe(engine, Base)


@pytest.fixture(scope="function")
def db_session():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.rollback()
        db.close()


@pytest.fixture(scope="function")
def client(db_session):
    def override_get_db():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def test_data(db_session):
    """Create test data and return test objects."""
    from app.models.clinic import Clinic
    from app.models.user import User
    from app.models.user_session import UserSession
    from app.models.patient import Patient
    from app.core.security import get_password_hash, create_access_token

    unique_id = str(uuid.uuid4())[:8]
    clinic_slug = f"test-clinic-{unique_id}"

    clinic = Clinic(
        name=f"Test Clinic {unique_id}", slug=clinic_slug, address="123 Test St", is_active=True
    )
    db_session.add(clinic)
    db_session.flush()

    user = User(hashed_password=get_password_hash("testpass123"), role="patient", is_active=True)
    db_session.add(user)
    db_session.flush()

    patient = Patient(
        user_id=user.id,
        clinic_id=clinic.id,
        diagnosis="M79.3 - Fibromyalgia",
    )
    db_session.add(patient)
    db_session.flush()

    session = UserSession(
        user_id=user.id,
        token_hash="test-session",
        is_active=True,
        created_at=datetime.now(timezone.utc),
        last_seen_at=datetime.now(timezone.utc),
        expires_at=datetime.now(timezone.utc) + timedelta(days=1),
    )
    db_session.add(session)
    db_session.flush()

    token = create_access_token(
        subject=str(user.id),
        role="patient",
        current_clinic_id=clinic.id,
        sid=str(session.id),
    )
    headers = {"Authorization": f"Bearer {token}", "X-Clinic-Slug": clinic_slug}

    return {
        "clinic": clinic,
        "user": user,
        "patient": patient,
        "headers": headers,
        "clinic_slug": clinic_slug,
    }


# ============================================================================
# DOCUMENTS ENDPOINT TESTS
# ============================================================================


class TestPatientDocuments:
    """Test the patient_documents.py endpoint."""

    def test_documents_endpoint_returns_200(self, client, test_data):
        """Basic test: endpoint should return 200."""
        headers = cast(dict[str, str], test_data["headers"])
        response = client.get("/api/patient/documents", headers=headers)
        assert response.status_code == 200
        data = response.json()
        assert "documents" in data
        assert "total" in data

    def test_documents_with_lab_result(self, client, test_data, db_session):
        """Test documents endpoint with a lab result."""
        from app.models.patient_lab_result import PatientLabResult

        patient = test_data["patient"]
        headers = cast(dict[str, str], test_data["headers"])

        lab = PatientLabResult(
            patient_id=patient.id,
            test_name="Hemoglobin",
            value=14.5,
            unit="g/dL",
            reference_min=12.0,
            reference_max=16.0,
            collected_at=datetime.now(timezone.utc),
            is_current=True,
            is_abnormal=False,
        )
        db_session.add(lab)
        db_session.flush()

        response = client.get("/api/patient/documents", headers=headers)
        assert response.status_code == 200
        data = response.json()
        assert data["total"] >= 1

        lab_docs = [d for d in data["documents"] if d["doc_type"] == "lab"]
        assert len(lab_docs) >= 1
        assert "download_url" in lab_docs[0]


# ============================================================================
# MDT CARE TEAM TESTS
# ============================================================================


class TestMDTCareTeam:
    """Test MDT team access for patients."""

    # test_patient_can_access_own_care_team removed: MDT is doctor-only
    # (_verify_mdt_access explicitly blocks patients with 403; route
    # /api/patient/mdt router was removed — see main.py:166).

    # test_patient_can_access_own_care_team_via_patient_endpoint removed:
    # /api/patient/mdt/team route was intentionally removed (main.py:166).

    def test_patient_cannot_access_other_patient_team(self, client, test_data, db_session):
        """Patient should NOT be able to access another patient's MDT team.

        MDT is doctor-only (_verify_mdt_access returns 403 for patient role).
        The endpoint still exists at /api/mdt/teams/patient/{id}.
        """
        from app.models.mdt import MdtTeam
        from app.models.patient import Patient
        from app.models.user import User
        from app.core.security import get_password_hash

        clinic = test_data["clinic"]
        headers = cast(dict[str, str], test_data["headers"])

        # Create doctor for lead
        doc_user = User(hashed_password=get_password_hash("test123"), role="doctor", is_active=True)
        db_session.add(doc_user)
        db_session.flush()

        other_user = User(
            hashed_password=get_password_hash("test123"), role="patient", is_active=True
        )
        db_session.add(other_user)
        db_session.flush()

        other_patient = Patient(
            user_id=other_user.id,
            clinic_id=clinic.id,
        )
        db_session.add(other_patient)
        db_session.flush()

        team = MdtTeam(
            patient_id=other_patient.id,
            lead_doctor_id=doc_user.id,
            clinic_id=clinic.id,
            team_name="Other Team",
            is_active=True,
        )
        db_session.add(team)
        db_session.flush()

        response = client.get(f"/api/mdt/teams/patient/{other_patient.id}", headers=headers)
        assert response.status_code in [403, 404]


# ============================================================================
# AUTHENTICATION TESTS
# ============================================================================


class TestPatientAuthentication:
    """Test authentication for patient endpoints."""

    def test_unauthorized_access_denied(self, client):
        """Verify endpoints require authentication."""
        endpoints = [
            "/api/patient/documents",
            # /api/patient/mdt/team removed — patient_mdt router intentionally
            # removed in main.py:166; route no longer exists, returns 404.
            "/api/patient/education",
            # /api/patient/nutrition removed — patient_nutrition router removed
            # in main.py (drug-table teardown); route no longer exists, returns 404.
        ]

        for endpoint in endpoints:
            response = client.get(endpoint)
            assert response.status_code in [401, 403], f"Endpoint {endpoint} should require auth"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
