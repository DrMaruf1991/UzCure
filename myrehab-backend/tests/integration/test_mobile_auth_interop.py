from __future__ import annotations

from tests.session_cookies import access_token as _session_access_token, session_tokens as _session_tokens
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from tests.session_cookies import session_tokens
from app.api.deps.tenant import resolve_clinic
from app.bootstrap.mobile_app import create_mobile_app
from app.core.security import get_password_hash
from app.db.database import Base, get_db
from app.main import app as full_app
from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.patient import Patient
from app.models.user import User
from tests.conftest_sqlite_helper import create_all_sqlite_safe, drop_all_sqlite_safe


PASSWORD = "Interop-password-123"


@pytest.fixture
def interop_world(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'mobile-auth-interop.db'}",
        connect_args={"check_same_thread": False},
    )
    create_all_sqlite_safe(engine, Base)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)

    with sessions.begin() as db:
        clinic_one = Clinic(id=801, name="Interop One", slug="interop-one")
        clinic_two = Clinic(id=802, name="Interop Two", slug="interop-two")
        db.add_all([clinic_one, clinic_two])

        patient = User(
            id=8101,
            role="patient",
            is_active=True,
            phone_verified=True,
            hashed_password=get_password_hash(PASSWORD),
        )
        patient.phone = "+998900008101"
        patient.full_name = "Interop Patient"
        doctor = User(
            id=8102,
            role="doctor",
            is_active=True,
            phone_verified=True,
            hashed_password=get_password_hash(PASSWORD),
        )
        doctor.phone = "+998900008102"
        doctor.full_name = "Interop Doctor"
        db.add_all([patient, doctor])
        db.flush()
        db.add_all(
            [
                Patient(id=8201, user_id=patient.id, clinic_id=clinic_one.id),
                Doctor(id=8202, user_id=doctor.id, specialty="physiotherapy", is_verified=True),
                DoctorClinicMembership(
                    doctor_user_id=doctor.id,
                    clinic_id=clinic_one.id,
                    status="active",
                    is_primary_membership=True,
                ),
            ]
        )

    def override_db():
        db = sessions()
        try:
            yield db
        finally:
            db.close()

    mobile_app = create_mobile_app()
    apps = (full_app, mobile_app)
    for app in apps:
        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[resolve_clinic] = lambda: clinic_one

    try:
        yield {
            "apps": apps,
            "full": TestClient(full_app),
            "mobile": TestClient(mobile_app),
            "clinic_one": clinic_one,
            "clinic_two": clinic_two,
        }
    finally:
        for app in apps:
            app.dependency_overrides.clear()
        drop_all_sqlite_safe(engine, Base)
        engine.dispose()


def _login(client: TestClient, phone: str) -> dict:
    response = client.post(
        "/api/auth/login",
        json={"phone": phone, "password": PASSWORD},
    )
    assert response.status_code == 200, response.text
    # W-11: the web service keeps the session in HttpOnly cookies only; the mobile service
    # still answers with body tokens. Either way the session's tokens are what is returned.
    return session_tokens(response)


def _identity(client: TestClient, access_token: str):
    return client.get(
        "/api/auth/session-context",
        headers={"Authorization": f"Bearer {access_token}"},
    )


def test_tokens_sessions_roles_and_tenants_interoperate_across_entrypoints(
    interop_world,
) -> None:
    full = interop_world["full"]
    mobile = interop_world["mobile"]

    full_login = _login(full, "+998900008101")
    assert _identity(mobile, full_login["access_token"]).status_code == 200

    rotated = mobile.post(
        "/api/auth/refresh",
        json={"refresh_token": full_login["refresh_token"]},
    )
    assert rotated.status_code == 200, rotated.text
    assert _identity(full, session_tokens(rotated)["access_token"]).status_code == 200

    full.cookies.clear()
    reused = full.post(
        "/api/auth/refresh",
        json={"refresh_token": full_login["refresh_token"]},
    )
    assert reused.status_code == 401

    logout_session = _login(full, "+998900008101")
    mobile.cookies.clear()
    logout = mobile.post(
        "/api/auth/logout",
        headers={"Authorization": f"Bearer {logout_session['access_token']}"},
    )
    assert logout.status_code == 200, logout.text
    full.cookies.clear()
    assert (
        full.post(
            "/api/auth/refresh",
            json={"refresh_token": logout_session["refresh_token"]},
        ).status_code
        == 401
    )

    doctor_login = _login(mobile, "+998900008102")
    assert _identity(full, doctor_login["access_token"]).status_code == 200
    assert (
        full.get(
            "/api/patient/home",
            headers={"Authorization": f"Bearer {doctor_login['access_token']}"},
        ).status_code
        == 403
    )

    patient_login = _login(full, "+998900008101")
    assert (
        mobile.get(
            "/api/doctor/patients",
            headers={"Authorization": f"Bearer {patient_login['access_token']}"},
        ).status_code
        == 403
    )

    for app in interop_world["apps"]:
        app.dependency_overrides[resolve_clinic] = lambda: interop_world["clinic_two"]
    full.cookies.clear()
    mobile.cookies.clear()
    full_denial = _identity(full, patient_login["access_token"])
    mobile_denial = _identity(mobile, patient_login["access_token"])
    assert full_denial.status_code == mobile_denial.status_code == 401
    assert full_denial.json()["error"]["message"] == mobile_denial.json()["error"]["message"]


def test_the_web_service_never_repeats_a_bearer_token_in_a_body(interop_world) -> None:
    """W-11. Staging code (host af85e149) answered the web /auth/login and /auth/refresh with
    access_token and refresh_token in the JSON body as well as in HttpOnly cookies; only
    /auth/workspace-access had been stripped (85921970). The web service now answers
    token_type="cookie" with no bearer in any sign-in or refresh body; the mobile service,
    whose clients store the body tokens, is unchanged."""
    full = interop_world["full"]
    mobile = interop_world["mobile"]

    web_login = full.post("/api/auth/login", json={"phone": "+998900008101", "password": PASSWORD})
    assert web_login.status_code == 200, web_login.text
    body = web_login.json()
    assert "access_token" not in body and "refresh_token" not in body, sorted(body)
    assert body["token_type"] == "cookie"
    assert body["csrf_token"] and body["role"] == "patient"
    assert session_tokens(web_login)["access_token"] and session_tokens(web_login)["refresh_token"]

    # The test client does not replay the Secure refresh cookie over http://testserver, so the
    # refresh token taken from that cookie is posted the way the cookie would carry it.
    refreshed = full.post(
        "/api/auth/refresh",
        json={"refresh_token": session_tokens(web_login)["refresh_token"]},
        headers={"X-CSRF-Token": body["csrf_token"]},
    )
    assert refreshed.status_code == 200, refreshed.text
    assert "access_token" not in refreshed.json() and "refresh_token" not in refreshed.json()
    assert refreshed.json()["token_type"] == "cookie"

    mobile.cookies.clear()
    phone_login = mobile.post("/api/auth/login", json={"phone": "+998900008101", "password": PASSWORD})
    assert phone_login.status_code == 200, phone_login.text
    assert _session_access_token(phone_login) and _session_tokens(phone_login)["refresh_token"]
    assert phone_login.json()["token_type"] == "bearer"

