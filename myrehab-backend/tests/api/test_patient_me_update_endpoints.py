from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_clinic_id, get_current_user
from app.api.endpoints.patients import router as patients_router
from app.db.database import Base, get_db
from app.models.clinic import Clinic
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

CLINIC_ID = 21
PATIENT_USER_ID = 901

app = FastAPI()
app.include_router(patients_router, prefix="/api/patients")


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


def override_get_current_clinic_id():
    return CLINIC_ID


def override_get_current_user_patient():
    return SimpleNamespace(id=PATIENT_USER_ID, role="patient", is_active=True)


def _seed_clinic_and_user(db):
    db.merge(Clinic(id=CLINIC_ID, name="Me Clinic", slug="me-clinic", is_active=True))
    db.merge(
        User(
            id=PATIENT_USER_ID,
            role="patient",
            is_active=True,
            hashed_password="x",
            full_name="Initial Name",
            phone="+998901000001",
        )
    )
    db.commit()


def _seed_patient_profile(db):
    db.merge(
        Patient(
            id=3001,
            clinic_id=CLINIC_ID,
            user_id=PATIENT_USER_ID,
            enrollment_status="active",
            diagnosis="Initial diagnosis",
        )
    )
    db.commit()


def _setup_app_overrides(current_user_override):
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_clinic_id] = override_get_current_clinic_id
    app.dependency_overrides[get_current_user] = current_user_override


def _teardown_app_overrides():
    app.dependency_overrides.clear()


def test_put_me_updates_profile_and_syncs_user():
    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()
    _seed_clinic_and_user(db)
    _seed_patient_profile(db)
    db.close()

    _setup_app_overrides(override_get_current_user_patient)
    client = TestClient(app)

    response = client.put(
        "/api/patients/me",
        json={
            "name": "Updated Name",
            "phone": "90 555 44 33",
            "diagnosis": "Updated diagnosis",
        },
    )

    _teardown_app_overrides()
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Updated Name"
    assert body["phone"] == "+998905554433"
    assert body["diagnosis"] == "Updated diagnosis"

    db = TestingSessionLocal()
    patient = db.query(Patient).filter(Patient.user_id == PATIENT_USER_ID, Patient.clinic_id == CLINIC_ID).first()
    user = db.query(User).filter(User.id == PATIENT_USER_ID).first()
    db.close()
    drop_all_sqlite_safe(engine, Base)

    assert patient is not None
    assert user.full_name == "Updated Name"
    assert user.phone == "+998905554433"
    assert patient.diagnosis == "Updated diagnosis"
    assert user is not None
    assert user.full_name == "Updated Name"
    assert user.phone == "+998905554433"


def test_patch_me_partially_updates_only_provided_fields():
    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()
    _seed_clinic_and_user(db)
    _seed_patient_profile(db)
    db.close()

    _setup_app_overrides(override_get_current_user_patient)
    client = TestClient(app)

    response = client.patch(
        "/api/patients/me",
        json={
            "name": "Patched Name",
        },
    )

    _teardown_app_overrides()
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Patched Name"
    assert body["phone"] == "+998901000001"
    assert body["diagnosis"] == "Initial diagnosis"

    db = TestingSessionLocal()
    patient = db.query(Patient).filter(Patient.user_id == PATIENT_USER_ID, Patient.clinic_id == CLINIC_ID).first()
    user = db.query(User).filter(User.id == PATIENT_USER_ID).first()
    db.close()
    drop_all_sqlite_safe(engine, Base)

    assert patient is not None
    assert user.full_name == "Patched Name"
    assert user.phone == "+998901000001"
    assert patient.diagnosis == "Initial diagnosis"
    assert user is not None
    assert user.full_name == "Patched Name"
    assert user.phone == "+998901000001"


def test_patch_me_phone_normalizes_and_syncs_user_phone():
    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()
    _seed_clinic_and_user(db)
    _seed_patient_profile(db)
    db.close()

    _setup_app_overrides(override_get_current_user_patient)
    client = TestClient(app)

    response = client.patch(
        "/api/patients/me",
        json={
            "phone": "(90)-777-66-55",
        },
    )

    _teardown_app_overrides()
    assert response.status_code == 200
    body = response.json()
    assert body["phone"] == "+998907776655"

    db = TestingSessionLocal()
    patient = db.query(Patient).filter(Patient.user_id == PATIENT_USER_ID, Patient.clinic_id == CLINIC_ID).first()
    user = db.query(User).filter(User.id == PATIENT_USER_ID).first()
    db.close()
    drop_all_sqlite_safe(engine, Base)

    assert patient is not None
    assert user.phone == "+998907776655"
    assert user is not None
    assert user.phone == "+998907776655"


def test_patch_me_persists_primary_language_and_returns_it():
    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()
    _seed_clinic_and_user(db)
    _seed_patient_profile(db)
    db.close()

    _setup_app_overrides(override_get_current_user_patient)
    client = TestClient(app)

    response = client.patch(
        "/api/patients/me",
        json={"primary_language": "ru"},
    )

    _teardown_app_overrides()
    assert response.status_code == 200
    assert response.json()["primary_language"] == "ru"

    db = TestingSessionLocal()
    patient = (
        db.query(Patient)
        .filter(Patient.user_id == PATIENT_USER_ID, Patient.clinic_id == CLINIC_ID)
        .first()
    )
    assert patient is not None
    assert patient.primary_language == "ru"
    db.close()
    drop_all_sqlite_safe(engine, Base)


def test_patch_me_rejects_unsupported_primary_language():
    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()
    _seed_clinic_and_user(db)
    _seed_patient_profile(db)
    db.close()

    _setup_app_overrides(override_get_current_user_patient)
    client = TestClient(app)

    response = client.patch(
        "/api/patients/me",
        json={"primary_language": "de"},
    )

    _teardown_app_overrides()
    drop_all_sqlite_safe(engine, Base)
    assert response.status_code == 422


def test_put_me_rejects_non_patient_role():
    def override_get_current_user_doctor():
        return SimpleNamespace(id=PATIENT_USER_ID, role="doctor", is_active=True)

    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()
    _seed_clinic_and_user(db)
    _seed_patient_profile(db)
    db.close()

    _setup_app_overrides(override_get_current_user_doctor)
    client = TestClient(app)

    response = client.put(
        "/api/patients/me",
        json={
            "name": "Doctor Should Not Update",
            "phone": "+998901234567",
            "diagnosis": "x",
        },
    )

    _teardown_app_overrides()
    drop_all_sqlite_safe(engine, Base)
    assert response.status_code == 403


def test_patch_me_returns_404_when_profile_missing_for_current_clinic():
    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()
    _seed_clinic_and_user(db)
    db.close()

    _setup_app_overrides(override_get_current_user_patient)
    client = TestClient(app)

    response = client.patch(
        "/api/patients/me",
        json={"name": "No Profile"},
    )

    _teardown_app_overrides()
    drop_all_sqlite_safe(engine, Base)
    assert response.status_code == 404


def test_post_me_is_not_available_anymore():
    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()
    _seed_clinic_and_user(db)
    _seed_patient_profile(db)
    db.close()

    _setup_app_overrides(override_get_current_user_patient)
    client = TestClient(app)

    response = client.post(
        "/api/patients/me",
        json={"name": "Legacy", "phone": "+998901111222"},
    )

    _teardown_app_overrides()
    drop_all_sqlite_safe(engine, Base)
    assert response.status_code == 405
