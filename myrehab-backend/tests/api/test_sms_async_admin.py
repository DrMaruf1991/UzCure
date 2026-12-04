import os
from tests.fixture_schema import create_tables, drop_tables

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_sms_async_admin.db")
os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("SMS_ASYNC_ENABLED", "true")
os.environ.setdefault("ENCRYPTION_KEY_V1", "I1481cUgUuhB3wWew0a8edZ3SfGXNcpZDhcZPj_ir18=")
os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-placeholder")

import json
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.endpoints.admin import CreateClinicAdminRequest, create_clinic_admin
from app.models.clinic import Clinic
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.password_setup_token import PasswordSetupToken
from app.models.sms_job import SMSJob
from app.models.user import User
from app.services.sms_service import sms_service

engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
    expire_on_commit=False,
)

TEST_TABLES = [
    Clinic.__table__,
    User.__table__,
    DoctorClinicMembership.__table__,
    PasswordSetupToken.__table__,
    SMSJob.__table__,
]


def setup_function():
    drop_tables(engine, TEST_TABLES)
    create_tables(engine, TEST_TABLES)


def test_create_clinic_admin_queues_sms_job():
    """create_clinic_admin creates SMSJob with account_setup_link template."""
    db = TestingSessionLocal()
    try:
        clinic = Clinic(name="Test Clinic", slug="test-clinic", address="Test", is_active=True)
        db.add(clinic)
        db.flush()

        super_admin = User(
            role="admin",
            is_active=True,
            phone="+998900000000",
            full_name="Super Admin",
            phone_verified=True,
        )
        db.add(super_admin)
        db.commit()

        payload = CreateClinicAdminRequest(
            full_name="Clinic Admin User",
            phone="+998912345678",
            clinic_id=clinic.id,
        )
        created = create_clinic_admin(payload=payload, db=db, current_user=super_admin)

        assert created.clinic_id == clinic.id
        assert created.phone == "+998912345678"
        assert created.sms_dispatched is True

        sms_jobs = db.query(SMSJob).all()
        assert len(sms_jobs) == 1
        job = sms_jobs[0]
        assert job.status == "queued"
        assert job.template_name == "account_setup_link"
        assert job.message is None
        assert job.template_params is not None
        params = json.loads(job.template_params)
        assert "url" in params
        assert "/sp/" in params["url"]

        # PasswordSetupToken created
        tokens = db.query(PasswordSetupToken).filter(
            PasswordSetupToken.is_used.is_(False)
        ).all()
        assert len(tokens) == 1
    finally:
        db.close()


def test_clinic_admin_sms_template_stays_within_160_for_reference_case():
    message = sms_service.clinic_admin_welcome_message("+998912345678", "Passwd091")
    assert len(message) <= 160
    assert message.startswith("UzCure: Siz uchun admin akkaunti yaratildi.")


def test_create_clinic_admin_request_normalizes_phone():
    payload = CreateClinicAdminRequest(
        full_name="Clinic Admin User",
        phone="(91) 234-56-78",
        clinic_id=1,
    )
    assert payload.phone == "+998912345678"
