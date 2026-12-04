from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_user
from app.api.deps.tenant import get_current_clinic_id, resolve_clinic
from app.api.endpoints.clinic_admin import router as clinic_admin_router
from app.api.endpoints.doctor_clinic_requests import router as doctor_clinic_requests_router
from app.db.database import Base, get_db
from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.user import User
from tests.conftest_sqlite_helper import create_all_sqlite_safe, drop_all_sqlite_safe

TEST_DATABASE_URL = "sqlite://"
engine = create_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

app = FastAPI()
app.include_router(clinic_admin_router, prefix="/api/clinic")
app.include_router(doctor_clinic_requests_router, prefix="/api/doctors")

CLINIC_ID = 501
ADMIN_ID = 7001
DOCTOR_ID = 7002

current_actor = {"role": "clinic_admin", "id": ADMIN_ID}


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


def override_get_current_clinic_id():
    return CLINIC_ID


def override_resolve_clinic():
    db = TestingSessionLocal()
    try:
        clinic = db.query(Clinic).filter(Clinic.id == CLINIC_ID).first()
        return clinic
    finally:
        db.close()


def override_get_current_user():
    actor_role = current_actor["role"]
    actor_id = current_actor["id"]
    return SimpleNamespace(id=actor_id, role=actor_role, full_name=f"{actor_role}-{actor_id}", is_active=True)


DOCTOR_PHONE = "+998901234567"


def _seed_base_data():
    from app.core.encryption import hash_field
    db = TestingSessionLocal()
    clinic = Clinic(id=CLINIC_ID, name="Invite Clinic", slug="invite-clinic", max_doctors=50, is_active=True)
    db.merge(clinic)

    admin_user = User(id=ADMIN_ID, role="clinic_admin", is_active=True, hashed_password="x")
    admin_user.full_name = "Clinic Admin"
    db.merge(admin_user)

    doctor_user = User(id=DOCTOR_ID, role="doctor", is_active=True, hashed_password="$2b$12$existing_password_hash")
    doctor_user.full_name = "Invited Doctor"
    # Set phone directly on encrypted field and its hash so phone-based lookup works.
    doctor_user.phone = DOCTOR_PHONE
    doctor_user.phone_hash = hash_field(DOCTOR_PHONE)
    db.merge(doctor_user)

    db.merge(Doctor(user_id=DOCTOR_ID, specialty="rehab", is_verified=False))

    # require_clinic_admin() checks that the clinic_admin has an active
    # DoctorClinicMembership in the resolved clinic (security gate added this
    # session). Seed that membership so the gate passes in tests.
    db.merge(DoctorClinicMembership(
        doctor_user_id=ADMIN_ID,
        clinic_id=CLINIC_ID,
        status="active",
        initiated_by="admin",
    ))
    db.commit()
    db.close()


def _setup_overrides():
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_clinic_id] = override_get_current_clinic_id
    app.dependency_overrides[get_current_user] = override_get_current_user
    # resolve_clinic is a new dependency added by require_clinic_admin; override
    # it so the security gate receives the seeded Clinic object rather than
    # attempting real slug/domain resolution (which 503s in a bare test db).
    app.dependency_overrides[resolve_clinic] = override_resolve_clinic


def _teardown():
    app.dependency_overrides.clear()
    drop_all_sqlite_safe(engine, Base)


def test_clinic_admin_invite_visible_in_doctor_endpoints_e2e():
    create_all_sqlite_safe(engine, Base)
    try:
        _seed_base_data()
        _setup_overrides()
        client = TestClient(app)

        # 1) Clinic admin invites doctor via unified POST /clinic/doctors endpoint.
        current_actor["role"] = "clinic_admin"
        current_actor["id"] = ADMIN_ID
        invite_response = client.post(
            "/api/clinic/doctors",
            json={
                "phone": DOCTOR_PHONE,
                "full_name": "Invited Doctor",
                "specialty": "rehab",
                "title": "Consultant",
                "employment_type": "contractor",
            },
        )

        assert invite_response.status_code == 201, invite_response.text
        invite_payload = invite_response.json()
        # action is "invited" since existing user with real password
        assert invite_payload["action"] in ("invited", "created")
        assert invite_payload["sms_dispatched"] is False  # doctor has real password

        # Fetch the membership ID from the DB directly
        db_check = TestingSessionLocal()
        from app.models.doctor_clinic_membership import DoctorClinicMembership as DCM
        membership_row = db_check.query(DCM).filter(
            DCM.doctor_user_id == DOCTOR_ID,
            DCM.clinic_id == CLINIC_ID,
            DCM.status == "invited",
        ).first()
        db_check.close()
        assert membership_row is not None
        membership_id = membership_row.id
        assert membership_row.initiated_by == "admin"

        # 2) Doctor can see invitation in canonical incoming+invited history view.
        current_actor["role"] = "doctor"
        current_actor["id"] = DOCTOR_ID
        incoming_invited_response = client.get("/api/doctors/join-requests?scope=incoming&status_filter=invited")
        assert incoming_invited_response.status_code == 200
        incoming_invited_payload = incoming_invited_response.json()
        assert incoming_invited_payload["total"] == 1
        assert incoming_invited_payload["requests"][0]["id"] == membership_id
        assert incoming_invited_payload["requests"][0]["initiated_by"] == "admin"
        assert incoming_invited_payload["requests"][0]["direction"] == "incoming"

        # 3) Doctor can also see it in /join-requests default (scope=all).
        all_requests_response = client.get("/api/doctors/join-requests")
        assert all_requests_response.status_code == 200
        all_requests_payload = all_requests_response.json()
        assert all_requests_payload["total"] == 1
        assert all_requests_payload["requests"][0]["id"] == membership_id
        assert all_requests_payload["requests"][0]["initiated_by"] == "admin"
        assert all_requests_payload["requests"][0]["direction"] == "incoming"

        # 4) Scope filters behave predictably.
        outgoing_response = client.get("/api/doctors/join-requests?scope=outgoing")
        incoming_response = client.get("/api/doctors/join-requests?scope=incoming")
        assert outgoing_response.status_code == 200
        assert outgoing_response.json()["total"] == 0
        assert incoming_response.status_code == 200
        assert incoming_response.json()["total"] == 1
        assert incoming_response.json()["requests"][0]["direction"] == "incoming"

        # 5) Doctor accepts invitation and status changes to active.
        accept_response = client.post(f"/api/doctors/invitations/{membership_id}/accept")
        assert accept_response.status_code == 200
        assert accept_response.json()["status"] == "active"
        assert accept_response.json()["direction"] == "incoming"

        invited_only_response = client.get("/api/doctors/join-requests?scope=incoming&status_filter=invited")
        active_only_response = client.get("/api/doctors/join-requests?status_filter=active")
        assert invited_only_response.status_code == 200
        assert invited_only_response.json()["total"] == 0
        assert active_only_response.status_code == 200
        assert active_only_response.json()["total"] == 1
        assert active_only_response.json()["requests"][0]["status"] == "active"
        assert active_only_response.json()["requests"][0]["direction"] == "incoming"

        db = TestingSessionLocal()
        membership = db.query(DoctorClinicMembership).filter(DoctorClinicMembership.id == membership_id).first()
        db.close()
        assert membership is not None
        assert membership.status == "active"
        assert membership.initiated_by == "admin"
    finally:
        _teardown()

