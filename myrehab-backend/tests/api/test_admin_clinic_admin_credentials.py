"""System-admin-created clinic admins get a one-time password.

Real in-memory SQLite and the endpoint function itself, so the test fails if
the credential handoff (Task 3 of the admin-hierarchy spec) regresses.
"""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.endpoints import admin
from app.core.security import verify_password
from app.models.clinic import Clinic
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.password_setup_token import PasswordSetupToken
from app.models.user import User
from app.models.user_session import UserSession
from tests.fixture_schema import create_tables, drop_tables

engine = create_engine(
    "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

TABLES = [
    Clinic.__table__,
    User.__table__,
    DoctorClinicMembership.__table__,
    PasswordSetupToken.__table__,
    UserSession.__table__,
]


@pytest.fixture
def db():
    create_tables(engine, TABLES)
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        drop_tables(engine, TABLES)


def _add(db, obj):
    db.add(obj)
    db.commit()
    db.refresh(obj)
    return obj


def test_create_clinic_admin_returns_one_time_credentials(db, monkeypatch):
    monkeypatch.setattr(admin, "enqueue_sms", lambda *a, **kw: None)
    clinic = _add(db, Clinic(name="A", slug="a", city="T", is_active=True, max_patients=5, max_doctors=5))
    system_admin = _add(db, User(role="admin", is_active=True))

    result = admin.create_clinic_admin(
        payload=admin.CreateClinicAdminRequest(full_name="Ali", phone="+998901234599", clinic_id=clinic.id),
        db=db, current_user=system_admin,
    )

    assert result.login == "+998901234599"
    assert result.must_change_password is True
    assert verify_password(result.temporary_password, db.get(User, result.id).hashed_password)
    assert result.sms_dispatched is True


def test_reset_clinic_admin_password_issues_new_password_and_revokes_sessions(db, monkeypatch):
    monkeypatch.setattr(admin, "enqueue_sms", lambda *a, **kw: None)
    clinic = _add(db, Clinic(name="A", slug="a", city="T", is_active=True, max_patients=5, max_doctors=5))
    system_admin = _add(db, User(role="admin", is_active=True))
    created = admin.create_clinic_admin(
        payload=admin.CreateClinicAdminRequest(full_name="Ali", phone="+998901234599", clinic_id=clinic.id),
        db=db, current_user=system_admin,
    )
    old_password = created.temporary_password
    now = datetime.now(timezone.utc)
    _add(db, UserSession(user_id=created.id, token_hash="h", is_active=True, created_at=now,
                         last_seen_at=now, expires_at=now + timedelta(days=1)))

    result = admin.reset_clinic_admin_password(user_id=created.id, db=db, current_user=system_admin)

    assert result.temporary_password != old_password
    assert verify_password(result.temporary_password, db.get(User, created.id).hashed_password)
    assert db.query(UserSession).filter(UserSession.user_id == created.id, UserSession.is_active.is_(True)).count() == 0
