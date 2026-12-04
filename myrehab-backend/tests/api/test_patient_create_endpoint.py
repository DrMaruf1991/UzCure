from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.endpoints.patients import router as patients_router
from app.api.deps import get_current_clinic_id, get_current_user
from app.db.database import Base, get_db
from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.doctor_patient import DoctorPatient
from app.models.patient import Patient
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
app.include_router(patients_router, prefix="/api/patients")

CLINIC_ID = 11
DOCTOR_USER_ID = 701
ADMIN_USER_ID = 702


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


def override_get_current_clinic_id():
    return CLINIC_ID


def override_get_current_user_doctor():
    return SimpleNamespace(id=DOCTOR_USER_ID, role="doctor", is_active=True)


def override_get_current_user_admin():
    return SimpleNamespace(id=ADMIN_USER_ID, role="admin", is_active=True)


def _seed_base_data(db):
    db.merge(Clinic(id=CLINIC_ID, name="Test Clinic", slug="default", is_active=True))
    db.merge(User(id=DOCTOR_USER_ID, role="doctor", is_active=True, hashed_password="x"))
    db.merge(Doctor(user_id=DOCTOR_USER_ID, is_verified=True))
    db.merge(
        DoctorClinicMembership(
            doctor_user_id=DOCTOR_USER_ID,
            clinic_id=CLINIC_ID,
            status="active",
            is_primary_membership=True,
        )
    )
    db.merge(User(id=ADMIN_USER_ID, role="admin", is_active=True, hashed_password="x"))
    db.commit()


def test_doctor_creates_patient_and_assigns_self():
    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()
    _seed_base_data(db)
    db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = override_get_current_user_doctor
    app.dependency_overrides[get_current_clinic_id] = override_get_current_clinic_id

    client = TestClient(app)
    response = client.post(
        "/api/patients",
        json={
            "full_name": "Ali Valiyev",
            "phone": "+998901112233",
            "diagnosis": "Lumbar strain",
        },
    )

    app.dependency_overrides.clear()
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "created"
    assert body["created_new_user"] is True
    assert body["created_new_enrollment"] is True
    assert body["assigned_doctor_id"] == DOCTOR_USER_ID

    db = TestingSessionLocal()
    patient = db.query(Patient).filter(Patient.id == body["patient_id"]).first()
    assignment = db.query(DoctorPatient).filter(DoctorPatient.patient_id == body["patient_id"]).first()
    db.close()
    drop_all_sqlite_safe(engine, Base)
    assert patient is not None
    assert assignment is not None
    assert assignment.doctor_id == DOCTOR_USER_ID


def test_admin_cannot_create_through_the_clinical_router():
    """Pinned a 200 ("admin creates but does not auto-assign") until 2026-09-29.
    POST /api/patients is the doctor's enrolment (require_verified_doctor); the
    system admin enrols through POST /api/admin/patients, which takes identity,
    phone and clinic and no diagnosis. Here it is refused before any write.
    """
    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()
    _seed_base_data(db)
    db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = override_get_current_user_admin
    app.dependency_overrides[get_current_clinic_id] = override_get_current_clinic_id

    client = TestClient(app)
    response = client.post(
        "/api/patients",
        json={
            "full_name": "Admin Created Patient",
            "phone": "+998901234567",
        },
    )

    app.dependency_overrides.clear()
    assert response.status_code == 403

    db = TestingSessionLocal()
    created = db.query(User).filter(User.full_name == "Admin Created Patient").first()
    assignments = db.query(DoctorPatient).count()
    db.close()
    drop_all_sqlite_safe(engine, Base)
    assert created is None
    assert assignments == 0
