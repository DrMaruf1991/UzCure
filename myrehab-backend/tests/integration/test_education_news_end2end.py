from types import SimpleNamespace

import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool
from sqlalchemy.orm import sessionmaker

from app.api.deps import get_current_clinic_id, get_current_user
from app.api.endpoints.doctor_education import router as doctor_education_router
from app.api.endpoints.patient_education_news import router as patient_learning_router
from app.db.database import Base, get_db
from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.doctor_board_question import DoctorBoardQuestion
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.patient import Patient
from app.models.patient_education_card import PatientEducationCard
from app.models.user import User
from tests.conftest_sqlite_helper import create_all_sqlite_safe, drop_all_sqlite_safe


TEST_DATABASE_URL = "sqlite://"
CLINIC_ID = 1
DOCTOR_USER_ID = 7
DOCTOR_PROFILE_ID = 70
PATIENT_USER_ID = 15
PATIENT_PROFILE_ID = 150

engine = create_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def _override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


def _override_get_current_clinic_id() -> int:
    return CLINIC_ID


def _seed_data() -> None:
    db = TestingSessionLocal()
    db.merge(Clinic(id=CLINIC_ID, name="Default Clinic", slug="default", is_active=True))

    db.merge(User(id=DOCTOR_USER_ID, role="doctor", is_active=True, hashed_password="x"))
    db.merge(
        Doctor(
            id=DOCTOR_PROFILE_ID,
            user_id=DOCTOR_USER_ID,
            specialty="orthopedics",
            # MyHub content requires a verified specialty (backend-o4-myhub-specialty-scoping).
            specialty_status="verified",
            is_verified=True,
        )
    )
    db.merge(
        DoctorClinicMembership(
            doctor_user_id=DOCTOR_USER_ID,
            clinic_id=CLINIC_ID,
            status="active",
            is_primary_membership=True,
        )
    )

    db.merge(User(id=PATIENT_USER_ID, role="patient", is_active=True, hashed_password="x"))
    db.merge(
        Patient(
            id=PATIENT_PROFILE_ID,
            clinic_id=CLINIC_ID,
            user_id=PATIENT_USER_ID,
            enrollment_status="active",
        )
    )

    db.merge(
        DoctorBoardQuestion(
            id=1,
            doctor_id=DOCTOR_PROFILE_ID,
            specialty="ortho",
            options={"A": "Option A", "B": "Option B", "C": "Option C", "D": "Option D"},
            correct_answer="B",
            explanation_en="Evidence supports B",
        )
    )
    db.merge(
        PatientEducationCard(
            id=1,
            patient_id=PATIENT_PROFILE_ID,
            theme_type="condition_explainer",
            title_en="Knee care basics",
            content_en="Use ice and gradual load.",
            is_read=False,
        )
    )
    db.commit()
    db.close()


def _build_client(user):
    app = FastAPI()
    app.include_router(doctor_education_router, prefix="/api")
    app.include_router(patient_learning_router, prefix="/api")

    def _override_get_current_user():
        return user

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_clinic_id] = _override_get_current_clinic_id
    app.dependency_overrides[get_current_user] = _override_get_current_user
    return TestClient(app)


def test_doctor_education_end2end_flow():
    create_all_sqlite_safe(engine, Base)
    _seed_data()

    doctor_user = SimpleNamespace(id=DOCTOR_USER_ID, role="doctor", is_active=True)
    client = _build_client(doctor_user)

    questions_resp = client.get("/api/doctor/education/board-questions")
    assert questions_resp.status_code == 200
    assert len(questions_resp.json()) == 1

    answer_resp = client.post(
        "/api/doctor/education/board-questions/1/answer",
        json={"selected_option": "B"},
    )
    assert answer_resp.status_code == 200
    assert answer_resp.json()["is_correct"] is True

    stats_resp = client.get("/api/doctor/education/stats")
    assert stats_resp.status_code == 200
    assert stats_resp.json()["questions_answered"] >= 1

    drop_all_sqlite_safe(engine, Base)


def test_patient_learning_end2end_flow_and_stats_fallback_without_table():
    create_all_sqlite_safe(engine, Base)
    _seed_data()

    db = TestingSessionLocal()
    db.execute(text("DROP TABLE IF EXISTS doctor_study_stats"))
    db.commit()
    db.close()

    doctor_user = SimpleNamespace(id=DOCTOR_USER_ID, role="doctor", is_active=True)
    doctor_client = _build_client(doctor_user)

    stats_resp = doctor_client.get("/api/doctor/education/stats")
    assert stats_resp.status_code == 200
    assert stats_resp.json()["questions_answered"] == 0

    patient_user = SimpleNamespace(id=PATIENT_USER_ID, role="patient", is_active=True)
    patient_client = _build_client(patient_user)

    cards_resp = patient_client.get("/api/patient/learning/cards")
    assert cards_resp.status_code == 200
    cards = cards_resp.json()
    assert cards == [], "legacy unreviewed clinical text cannot be delivered"
    assert patient_client.post("/api/patient/learning/cards/1/read").status_code == 404
    assert patient_client.put("/api/patient/learning/cards/1/reaction", json={"reaction": "like"}).status_code == 404
    history_resp = patient_client.get("/api/patient/learning/history")
    assert history_resp.status_code == 200
    assert history_resp.json()["cards"] == []
    stats_resp = patient_client.get("/api/patient/learning/stats")
    assert stats_resp.status_code == 200
    assert stats_resp.json()["total_articles_read"] == 0
    with TestingSessionLocal() as db:
        stored = db.get(PatientEducationCard, 1)
        assert stored.content_en == "Use ice and gradual load."
        assert stored.is_read is False

    drop_all_sqlite_safe(engine, Base)


def test_missing_feed_and_cards_tables_return_503():
    create_all_sqlite_safe(engine, Base)
    _seed_data()

    db = TestingSessionLocal()
    db.execute(text("DROP TABLE IF EXISTS doctor_journal_feeds"))
    db.execute(text("DROP TABLE IF EXISTS patient_education_cards"))
    db.commit()
    db.close()

    doctor_user = SimpleNamespace(id=DOCTOR_USER_ID, role="doctor", is_active=True)
    doctor_client = _build_client(doctor_user)
    doctor_feed_resp = doctor_client.get("/api/doctor/education/journal-feed")
    assert doctor_feed_resp.status_code == 503

    patient_user = SimpleNamespace(id=PATIENT_USER_ID, role="patient", is_active=True)
    patient_client = _build_client(patient_user)
    patient_cards_resp = patient_client.get("/api/patient/learning/cards")
    assert patient_cards_resp.status_code == 503

    drop_all_sqlite_safe(engine, Base)




@pytest.fixture(autouse=True)
def isolated_education_database():
    # A failed assertion must not leave memberships for the next test to merge
    # without their primary key. This engine belongs only to this module.
    drop_all_sqlite_safe(engine, Base)
    yield
    drop_all_sqlite_safe(engine, Base)
