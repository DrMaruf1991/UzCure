"""Protected plan media through playback handles, on real PostgreSQL under RLS.

Seeding uses the real media lifecycle (preview, the Doctor's explicit
inspection, confirmation, approval/activation) on the superuser test session.
Every request under test then runs through the real `get_db` on sessions that
`SET ROLE` to the restricted runtime role (NOSUPERUSER, NOBYPASSRLS) with the
real RLS listener, so the tenant setting each request asserts is what the
database enforces. No provider call; the remote importer is the existing stub.
"""

# ruff: noqa: F401, F811
# The imported pytest fixtures are discovered by name and injected as arguments.
import os
import re
from datetime import datetime, timezone

import pytest
from tests.features.plan_generation.api.current_plan_fixture import review_fields
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

from tests.features.plan_generation.api.test_confirmed_media import (
    CONTENT,
    _disable_rate_limit,
    _seed_fk_targets,
    approval_client,
    authenticated_fixture,
    client,
    confirm_body,
    db_session,
    preview_body,
    setup,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "postgresql" not in os.environ.get("TEST_DATABASE_URL", ""),
        reason="Requires dedicated Postgres",
    ),
]

SIGNED = "claude-media-signed"
SECOND = "claude-media-second"
SITE = {"Sec-Fetch-Site": "same-site"}


@pytest.fixture
def published(client, db_session, monkeypatch):
    """ARRANGES a doctor-confirmed demonstration on an activated plan; asserts nothing.

    The Doctor's inspection record is arranged directly (previewed_at), so the
    arrangement is identical before and after the inspection correction; the
    inspection contract itself is asserted in test bodies
    (test_confirmed_media.py and the unit suites). Requests under test then
    authenticate for real, on sessions running as the restricted runtime role.
    """
    from app.main import app
    from app.models.caregiver import CaregiverLink
    from app.models.clinic import Clinic
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.patient import Patient
    from app.models.plan_generation_media import PlanGenerationMedia
    from app.models.user import User

    job_id, _ = setup(db_session, monkeypatch)
    base = f"/api/plans/jobs/{job_id}"
    value = client.post(base + "/media/preview", json=preview_body()).json()
    db_session.query(PlanGenerationMedia).filter_by(id=value["asset_id"]).update(
        {"previewed_at": datetime.now(timezone.utc)})
    db_session.commit()
    client.post(base + f"/media/{value['asset_id']}/confirm", json=confirm_body(value))
    db_session.add_all([User(id=11, role="patient", is_active=True), User(id=12, role="caregiver", is_active=True),
                        User(id=14, role="gp", is_active=True)])
    db_session.get(Patient, 1).user_id = 11
    db_session.commit()
    client.post(base + "/approve-activate", json={**review_fields(client, job_id), **{
        "expected_patient_id": 1, "expected_edit_count": 1, "note": "Reviewed exact exercise demonstration"}})

    # The media's clinic is NOT what the API host resolves without a header.
    db_session.execute(text("UPDATE clinics SET slug=:slug WHERE id=1"), {"slug": SIGNED})
    db_session.add_all([
        Clinic(id=901, name="Host default clinic", slug="default"),
        Clinic(id=902, name="Second clinic", slug=SECOND),
        DoctorClinicMembership(doctor_user_id=7, clinic_id=1, status="active", is_primary_membership=True),
        DoctorClinicMembership(doctor_user_id=7, clinic_id=902, status="active"),
        CaregiverLink(patient_id=1, caregiver_user_id=12, caregiver_name="Synthetic caregiver",
                      accepted_at=datetime.now(timezone.utc), is_active=True, can_view_exercises=True),
    ])
    db_session.commit()

    role = os.environ.get("SOURCE_PERMISSION_TEST_ROLE", "myrehab_app")
    assert re.fullmatch(r"[a-z][a-z0-9_]*", role)
    restricted = create_engine(os.environ["TEST_DATABASE_URL"], pool_size=4, max_overflow=0)

    @event.listens_for(restricted, "connect")
    def runtime_role(connection, _record):
        # Committed, so the pool's reset-on-return ROLLBACK cannot revert it.
        with connection.cursor() as cursor:
            cursor.execute(f"SET ROLE {role}")
        connection.commit()

    from app.db import database
    from app.db.rls_session import install_rls_session_listener

    factory = sessionmaker(bind=restricted, autocommit=False, autoflush=False, expire_on_commit=False)
    install_rls_session_listener(factory)
    monkeypatch.setattr(database, "SessionLocal", factory)
    app.dependency_overrides.clear()  # real token, clinic and user resolution from here on
    try:
        yield {"job_id": job_id, "asset_id": value["asset_id"], "restricted": restricted, "role": role}
    finally:
        restricted.dispose()


def token(db, user_id, role, clinic_id):
    from tests.support import issue_session_token

    issued = issue_session_token(db, user_id=user_id, role=role, clinic_id=clinic_id)
    db.commit()
    return issued


def request(client, method, path, cookie=None, **headers):
    """Send what a browser sends: the session cookie, and for a state-changing
    request the double-submit CSRF cookie and header exactly as apiFetch does."""
    from starlette.responses import Response

    from app.core.auth_cookies import issue_csrf_token
    from app.core.config import settings

    client.cookies.clear()
    if cookie:
        client.cookies.set(settings.COOKIE_NAME_ACCESS, cookie)
    if method not in ("GET", "HEAD", "OPTIONS"):
        csrf = issue_csrf_token(Response())
        client.cookies.set(settings.CSRF_COOKIE_NAME, csrf)
        headers[settings.CSRF_HEADER_NAME] = csrf
    return client.request(method, path, headers=headers)


def issue(client, published, cookie, slug=SIGNED):
    return request(client, "POST", f"/api/plans/jobs/{published['job_id']}/media/{published['asset_id']}/playback",
                   cookie, **{"X-Clinic-Slug": slug})


def issued_handle(client, published, cookie):
    response = issue(client, published, cookie)
    assert response.status_code == 200, response.text
    return response.json()


def play(client, issued, cookie, **headers):
    return request(client, "GET", "/api" + issued["playback_path"], cookie, **{**SITE, **headers})


def test_the_restricted_role_enforces_clinic_isolation_on_media_rows(published):
    for _ in range(2):  # a pooled connection keeps the role across checkout/return cycles
        with published["restricted"].connect() as connection:
            flags = connection.execute(text(
                "SELECT current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")).one()
            assert tuple(flags) == (published["role"], False, False)
    with published["restricted"].begin() as connection:
        connection.execute(text("SELECT set_config('app.bypass_rls', '', true)"))
        connection.execute(text("SELECT set_config('app.clinic_id', '902', true)"))
        assert connection.execute(text("SELECT count(*) FROM plan_generation_media WHERE id=:id"),
                                  {"id": published["asset_id"]}).scalar() == 0
        connection.execute(text("SELECT set_config('app.clinic_id', '1', true)"))
        assert connection.execute(text("SELECT count(*) FROM plan_generation_media WHERE id=:id"),
                                  {"id": published["asset_id"]}).scalar() == 1


@pytest.mark.parametrize("user_id,role", [(7, "doctor"), (11, "patient"), (12, "caregiver")])
def test_each_clinical_recipient_streams_ranges_from_a_cookie_only_media_request(published, approval_client, db_session, user_id, role):
    cookie = token(db_session, user_id, role, 1)
    header_less = request(approval_client, "GET", f"/api/plans/jobs/{published['job_id']}/media/{published['asset_id']}/content", cookie)
    assert header_less.status_code == 401  # the ordinary route still needs the clinic header
    issued = issued_handle(approval_client, published, cookie)
    opening = play(approval_client, issued, cookie, Range="bytes=0-")
    assert opening.status_code == 206 and opening.content == CONTENT, opening.text
    assert opening.headers["cross-origin-resource-policy"] == "same-site"
    assert play(approval_client, issued, cookie, Range="bytes=-10").content == CONTENT[-10:]
    assert request(approval_client, "HEAD", "/api" + issued["playback_path"], cookie, **SITE).status_code == 200


def test_a_caregiver_link_ended_after_issuance_is_refused(published, approval_client, db_session):
    from app.models.caregiver import CaregiverLink

    cookie = token(db_session, 12, "caregiver", 1)
    issued = issued_handle(approval_client, published, cookie)
    assert play(approval_client, issued, cookie).status_code == 200
    db_session.query(CaregiverLink).filter_by(caregiver_user_id=12).update({"is_active": False})
    db_session.commit()
    assert play(approval_client, issued, cookie).status_code == 404


def test_an_ended_enrollment_is_refused(published, approval_client, db_session):
    from app.models.patient import Patient

    cookie = token(db_session, 11, "patient", 1)
    issued = issued_handle(approval_client, published, cookie)
    db_session.get(Patient, 1).enrollment_status = "discharged"
    db_session.commit()
    assert play(approval_client, issued, cookie).status_code == 404


def test_a_doctor_membership_ended_mid_session_is_refused(published, approval_client, db_session):
    from app.models.doctor_clinic_membership import DoctorClinicMembership

    cookie = token(db_session, 7, "doctor", 1)
    issued = issued_handle(approval_client, published, cookie)
    assert play(approval_client, issued, cookie).status_code == 200
    db_session.query(DoctorClinicMembership).filter_by(doctor_user_id=7, clinic_id=1).update({"status": "left"})
    db_session.commit()
    assert play(approval_client, issued, cookie).status_code == 404


def test_a_session_revoked_mid_session_is_refused(published, approval_client, db_session):
    from app.core.security import decode_token
    from app.models.user_session import UserSession

    cookie = token(db_session, 11, "patient", 1)
    issued = issued_handle(approval_client, published, cookie)
    db_session.get(UserSession, int(decode_token(cookie)["sid"])).revoked_at = datetime.now(timezone.utc)
    db_session.commit()
    assert play(approval_client, issued, cookie).status_code == 401


def test_a_gp_without_a_territorial_grant_cannot_obtain_a_handle(published, approval_client, db_session):
    cookie = token(db_session, 14, "gp", 1)
    assert issue(approval_client, published, cookie).status_code == 404


def test_another_clinic_of_a_multi_clinic_doctor_cannot_reach_the_media(published, approval_client, db_session):
    second = token(db_session, 7, "doctor", 902)
    # The session signed for the second clinic cannot name the first one...
    assert issue(approval_client, published, second, slug=SIGNED).status_code == 401
    # ...and in its own clinic the job and asset do not exist.
    assert issue(approval_client, published, second, slug=SECOND).status_code == 404
    # A server-issued handle wrongly bound to the second clinic still reads nothing:
    # the request asserts clinic 902 to the database and the asset is clinic 1's.
    from app.core.security import decode_token
    from app.features.plan_generation.infrastructure.media_playback import PlaybackBinding, issue_handle
    from app.models.plan_generation_media import PlanGenerationMedia

    asset = db_session.get(PlanGenerationMedia, published["asset_id"])
    forged, _ = issue_handle(PlaybackBinding(
        user_id=7, session_id=int(decode_token(second)["sid"]), clinic_id=902,
        job_id=published["job_id"], asset_id=published["asset_id"], storage_kind=asset.storage_kind,
        content_sha256=asset.content_sha256, review_identity=None))
    assert play(approval_client, {"playback_path": f"/plans/media/playback/{forged}"}, second).status_code == 404


def test_a_handle_is_bound_to_the_session_it_was_issued_to(published, approval_client, db_session):
    cookie = token(db_session, 11, "patient", 1)
    issued = issued_handle(approval_client, published, cookie)
    assert play(approval_client, issued, token(db_session, 11, "patient", 1)).status_code == 404
    assert play(approval_client, issued, token(db_session, 7, "doctor", 1)).status_code == 404
    assert play(approval_client, issued, None).status_code == 401
    assert play(approval_client, issued, cookie, **{"Sec-Fetch-Site": "cross-site"}).status_code == 404
