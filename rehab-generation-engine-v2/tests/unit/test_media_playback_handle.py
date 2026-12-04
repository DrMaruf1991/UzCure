# ruff: noqa: F401, F811
# The imported pytest fixtures are discovered by name and injected as arguments.
"""A browser media element plays protected plan media through HTTP ranges.

`<video src>` sends the session cookie and nothing else. The content route
resolves its clinic from X-Clinic-Slug, else the API host, else the default
clinic, and refuses an ordinary session whose signed clinic differs (executed:
401 "Token clinic context does not match the current domain clinic"). The web
viewer therefore downloaded whole objects through fetch and played a blob: no
Range request, no seek before the complete download.

A playback handle is issued by an ordinary authenticated API call and selects
exactly one principal, session, clinic, job, asset and asset identity. Every
read presenting it must carry the same live session cookie and is
re-authorized. These tests use the REAL media router and the REAL session
authentication on SQLite (assert_patient_access is stubbed by the shared media
fixture; patient-level access is covered by the PostgreSQL suite).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.features.plan_generation.api import media_routes as routes
from app.models.plan_generation_media import PlanGenerationMedia
from tests.unit.test_confirmed_plan_media import MP4, SCOPE, db, preview
from tests.unit.test_native_media_content_route import native

SIGNED_SLUG = "signed-clinic"  # clinic 1, where the media lives and the doctor works
HOST_CLINIC = 900  # what the API host resolves without a header


@pytest.fixture
def world(db, monkeypatch):
    from app.core.config import settings
    from app.core.security import create_access_token
    from app.db.database import get_db
    from app.models.clinic import Clinic
    from app.models.doctor import Doctor
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.user import User
    from app.models.user_session import UserSession
    from tests.support import create_sqlite_schema

    create_sqlite_schema(db.get_bind())
    db.add_all([
        Clinic(id=1, name="Signed clinic", slug=SIGNED_SLUG),
        Clinic(id=HOST_CLINIC, name="Host clinic", slug="default"),
        Clinic(id=2, name="Other clinic", slug="other-clinic"),
        Doctor(user_id=7, specialty="rehab", specialty_status="confirmed", is_verified=True),
        DoctorClinicMembership(doctor_user_id=7, clinic_id=1, status="active", is_primary_membership=True),
        User(id=8, role="doctor", is_active=True),
        Doctor(user_id=8, specialty="rehab", specialty_status="confirmed", is_verified=True),
        DoctorClinicMembership(doctor_user_id=8, clinic_id=1, status="active"),
    ])
    db.get(User, 7).is_active = True
    db.commit()
    value = preview(db)

    app = FastAPI()
    app.include_router(routes.router, prefix="/api/plans")

    def session_db():
        yield db

    app.dependency_overrides[get_db] = session_db
    client = TestClient(app)

    def token(user_id=7, clinic=1, revoked=False):
        now = datetime.now(timezone.utc)
        sess = UserSession(user_id=user_id, token_hash="", device_info="test", ip_address="127.0.0.1",
                           is_active=True, created_at=now, last_seen_at=now,
                           expires_at=now + timedelta(days=1), revoked_at=now if revoked else None)
        db.add(sess)
        db.commit()
        return create_access_token(subject=str(user_id), role="doctor", is_verified=True,
                                   current_clinic_id=clinic, sid=str(sess.id))

    def call(method, path, *, cookie=None, json=None, **headers):
        client.cookies.clear()
        if cookie is not None:
            client.cookies.set(settings.COOKIE_NAME_ACCESS, cookie)
        return client.request(method, path, headers=headers, json=json)

    def issue(cookie):
        response = call("POST", f"/api/plans/jobs/{SCOPE['job_id']}/media/{value['asset_id']}/playback",
                        cookie=cookie, **{"X-Clinic-Slug": SIGNED_SLUG})
        assert response.status_code == 200, response.text
        return response.json()

    yield type("World", (), dict(db=db, value=value, token=staticmethod(token), call=staticmethod(call),
                                 issue=staticmethod(issue)))
    client.close()


SAME_ORIGIN = {"Sec-Fetch-Site": "same-origin"}


def play(world, issued, cookie, method="GET", **headers):
    return world.call(method, "/api" + issued["playback_path"], cookie=cookie, **{**SAME_ORIGIN, **headers})


def test_a_cookie_only_media_element_request_streams_ranges_under_the_issued_clinic(world):
    cookie = world.token()
    issued = world.issue(cookie)
    assert issued["playback_path"].startswith("/plans/media/playback/") and "?" not in issued["playback_path"]
    assert datetime.fromisoformat(issued["expires_at"]) <= datetime.now(timezone.utc) + timedelta(minutes=10, seconds=5)
    opening = play(world, issued, cookie, Range="bytes=0-")
    assert opening.status_code == 206, opening.text
    assert opening.content == MP4
    assert opening.headers["content-range"] == f"bytes 0-{len(MP4) - 1}/{len(MP4)}"
    assert opening.headers["accept-ranges"] == "bytes"
    assert opening.headers["cross-origin-resource-policy"] == "same-site"
    assert opening.headers["cache-control"] == "private, no-store"
    assert opening.headers["vary"] == "Cookie, Sec-Fetch-Site"
    seek = play(world, issued, cookie, Range="bytes=20-29")
    assert seek.status_code == 206 and seek.content == MP4[20:30]
    whole = play(world, issued, cookie)
    assert whole.status_code == 200 and whole.content == MP4
    head = play(world, issued, cookie, method="HEAD")
    assert head.status_code == 200 and head.content == b"" and head.headers["content-length"] == str(len(MP4))
    beyond = play(world, issued, cookie, Range=f"bytes={len(MP4)}-")
    assert beyond.status_code == 416 and beyond.headers["content-range"] == f"bytes */{len(MP4)}"


def test_playing_never_records_the_doctors_inspection(world):
    cookie = world.token()
    issued = world.issue(cookie)
    assert play(world, issued, cookie, Range="bytes=0-").status_code == 206
    assert play(world, issued, cookie).status_code == 200
    world.db.expire_all()
    assert world.db.get(PlanGenerationMedia, world.value["asset_id"]).previewed_at is None


def test_the_ordinary_content_route_is_unchanged_for_a_header_less_request(world):
    cookie = world.token()
    path = f"/api/plans/jobs/{SCOPE['job_id']}/media/{world.value['asset_id']}/content"
    refused = world.call("GET", path, cookie=cookie)
    assert refused.status_code == 401
    assert refused.json()["detail"] == "Token clinic context does not match the current domain clinic"
    assert world.call("GET", path, cookie=cookie, **{"X-Clinic-Slug": SIGNED_SLUG}).content == MP4


def test_issuance_requires_the_full_content_authorization(world):
    cookie = world.token(user_id=8)  # another doctor of the same clinic, not the preview owner
    response = world.call("POST", f"/api/plans/jobs/{SCOPE['job_id']}/media/{world.value['asset_id']}/playback",
                          cookie=cookie, **{"X-Clinic-Slug": SIGNED_SLUG})
    assert response.status_code == 404
    missing = world.call("POST", f"/api/plans/jobs/{SCOPE['job_id']}/media/not-an-asset/playback",
                         cookie=world.token(), **{"X-Clinic-Slug": SIGNED_SLUG})
    assert missing.status_code == 404
    assert world.call("POST", f"/api/plans/jobs/{SCOPE['job_id']}/media/{world.value['asset_id']}/playback",
                      **{"X-Clinic-Slug": SIGNED_SLUG}).status_code == 401


def test_no_session_cookie_is_refused(world):
    issued = world.issue(world.token())
    assert play(world, issued, None).status_code == 401


def test_a_different_session_of_the_same_user_is_refused(world):
    issued = world.issue(world.token())
    assert play(world, issued, world.token()).status_code == 404


def test_another_user_cannot_use_the_handle(world):
    issued = world.issue(world.token())
    assert play(world, issued, world.token(user_id=8)).status_code == 404


def test_a_session_revoked_after_issuance_is_refused(world):
    from app.models.user_session import UserSession
    from app.core.security import decode_token

    cookie = world.token()
    issued = world.issue(cookie)
    session = world.db.get(UserSession, int(decode_token(cookie)["sid"]))
    session.revoked_at = datetime.now(timezone.utc)
    world.db.commit()
    assert play(world, issued, cookie).status_code == 401


def test_a_membership_ended_after_issuance_is_refused_regardless_of_the_feature_flag(world):
    from app.models.doctor_clinic_membership import DoctorClinicMembership

    cookie = world.token()
    issued = world.issue(cookie)
    world.db.query(DoctorClinicMembership).filter_by(doctor_user_id=7, clinic_id=1).update({"status": "left"})
    world.db.commit()
    assert play(world, issued, cookie).status_code == 404


def test_a_changed_asset_identity_is_refused(world):
    cookie = world.token()
    issued = world.issue(cookie)
    world.db.get(PlanGenerationMedia, world.value["asset_id"]).content_sha256 = "0" * 64
    world.db.commit()
    assert play(world, issued, cookie).status_code == 404


def test_an_altered_or_foreign_handle_is_refused(world):
    cookie = world.token()
    issued = world.issue(cookie)
    path = issued["playback_path"]
    altered = path[:-6] + ("A" if path[-6] != "A" else "B") + path[-5:]
    assert world.call("GET", "/api" + altered, cookie=cookie, **SAME_ORIGIN).status_code == 404
    assert world.call("GET", "/api/plans/media/playback/" + "A" * 160, cookie=cookie, **SAME_ORIGIN).status_code == 404


def test_an_expired_handle_is_refused(world, monkeypatch):
    from app.features.plan_generation.infrastructure import media_playback

    cookie = world.token()
    issued = world.issue(cookie)
    monkeypatch.setattr(media_playback, "HANDLE_TTL_SECONDS", -120)
    assert play(world, issued, cookie).status_code == 404


@pytest.mark.parametrize("site,status", [("cross-site", 404), ("none", 404), ("same-site", 200), ("same-origin", 200)])
def test_fetch_site_policy(world, site, status):
    cookie = world.token()
    issued = world.issue(cookie)
    assert play(world, issued, cookie, **{"Sec-Fetch-Site": site}).status_code == status


def test_a_request_without_fetch_metadata_is_decided_by_the_session_alone(world):
    cookie = world.token()
    issued = world.issue(cookie)
    response = world.call("GET", "/api" + issued["playback_path"], cookie=cookie)
    assert response.status_code == 200 and response.content == MP4
    assert world.call("GET", "/api" + issued["playback_path"]).status_code == 401


def test_a_native_stream_rechecks_current_clinic_access_before_every_chunk(world, native, monkeypatch):
    from contextlib import contextmanager

    from fastapi import HTTPException

    from app.models.doctor_clinic_membership import DoctorClinicMembership

    db, asset_id, _, store, _ = native
    assert asset_id == world.value["asset_id"]
    cookie = world.token()
    issued = world.issue(cookie)
    served = play(world, issued, cookie, Range="bytes=4-15")
    assert served.status_code == 206 and served.content == MP4[4:16]
    reads = store.reads
    chunk_session = routes.native_authority_session

    @contextmanager
    def membership_ends_before_the_chunk():
        # The request-level check has already passed; the membership ends when
        # the chunk's fresh authority transaction opens.
        db.query(DoctorClinicMembership).filter_by(doctor_user_id=7, clinic_id=1).update({"status": "left"})
        db.commit()
        with chunk_session() as current:
            yield current

    monkeypatch.setattr(routes, "native_authority_session", membership_ends_before_the_chunk)
    # Headers are already sent for a stream, so the refusal ends the response
    # (Starlette: "response already started"); its cause is the access refusal.
    with pytest.raises(Exception) as refused:
        play(world, issued, cookie)
    chain, error = [], refused.value
    while error is not None:
        chain.append(error)
        error = error.__cause__ or error.__context__
    assert any(isinstance(e, HTTPException) and e.status_code == 404 for e in chain), chain
    assert any(isinstance(e, HTTPException) and e.status_code == 403
               and "active membership" in str(e.detail) for e in chain), chain
    assert store.reads == reads  # no storage read, no byte emitted



def test_the_inspection_route_is_the_doctors_explicit_bound_action(world):
    body = {"preview_token": world.value["preview_token"], "exercise_path": world.value["exercise_path"],
            "expected_patient_id": SCOPE["patient_id"], "expected_edit_count": SCOPE["revision"]}
    path = f"/api/plans/jobs/{SCOPE['job_id']}/media/{world.value['asset_id']}/inspect"
    slug = {"X-Clinic-Slug": SIGNED_SLUG}

    def recorded():
        world.db.expire_all()
        return world.db.get(PlanGenerationMedia, world.value["asset_id"]).previewed_at

    assert world.call("POST", path, json=body, **slug).status_code == 401
    other = world.call("POST", path, cookie=world.token(user_id=8), json=body, **slug)
    assert other.status_code == 404  # not the preview owner: indistinguishable from absent
    wrong = world.call("POST", path, cookie=world.token(), json={**body, "preview_token": "x" * 40}, **slug)
    assert wrong.status_code == 404
    assert recorded() is None
    done = world.call("POST", path, cookie=world.token(), json=body, **slug)
    assert done.status_code == 200, done.text
    assert done.json()["asset_id"] == world.value["asset_id"] and done.json()["previewed_at"]
    assert recorded() is not None


def test_the_shipped_web_flow_confirms_and_the_previous_web_flow_is_refused_by_design(world):
    """Lockstep with the web client (frontend lib/media-playback.ts + exercise-video.tsx).

    Shipped flow: preview -> POST playback -> media element Range reads of the
    handle -> the Doctor plays it: POST inspect -> POST confirm. Previous flow
    (frontend d1879755 exercise-video.tsx:233,246): full GET of preview_path ->
    POST confirm. A byte read is not the Doctor's inspection, so the previous
    client is refused; engine and web client must ship together.
    """
    slug = {"X-Clinic-Slug": SIGNED_SLUG}
    body = {"preview_token": world.value["preview_token"], "exercise_path": world.value["exercise_path"],
            "expected_patient_id": SCOPE["patient_id"], "expected_edit_count": SCOPE["revision"]}
    base = f"/api/plans/jobs/{SCOPE['job_id']}/media/{world.value['asset_id']}"
    cookie = world.token()

    whole = world.call("GET", f"{base}/content", cookie=cookie, **slug)
    assert whole.status_code == 200 and whole.content == MP4
    refused = world.call("POST", f"{base}/confirm", cookie=cookie, json=body, **slug)
    assert refused.status_code == 409 and "Open the demonstration preview" in refused.text

    issued = world.issue(cookie)
    assert play(world, issued, cookie, Range="bytes=0-").status_code == 206
    assert play(world, issued, cookie, Range="bytes=40-79").content == MP4[40:80]
    still_refused = world.call("POST", f"{base}/confirm", cookie=cookie, json=body, **slug)
    assert still_refused.status_code == 409  # streaming is not inspection either
    assert world.call("POST", f"{base}/inspect", cookie=cookie, json=body, **slug).status_code == 200
    confirmed = world.call("POST", f"{base}/confirm", cookie=cookie, json=body, **slug)
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "confirmed" and confirmed.json()["edit_count"] == 1
