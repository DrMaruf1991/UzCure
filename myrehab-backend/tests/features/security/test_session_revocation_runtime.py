"""Runtime auth/session revocation guard — the per-request enforcement in
app/api/deps.get_current_user that stops a logged-out, deactivated, or
refresh-rotated-out token from keeping PHI access.

test_auth_login.py covers LOGIN-time rejection (403 for an inactive user at
login, session revoke on password reset). It does NOT cover the runtime path:
an already-issued access token must be rejected on the NEXT request once its
session is revoked (logout / admin force-revoke) or the user is deactivated
(admin / GDPR). Without get_current_user re-checking user.is_active and the
token's sid against UserSession.revoked_at every request, a stolen or
logged-out access token stays valid until natural expiry — an auth bypass on
PHI. This freezes those checks so a get_current_user refactor cannot silently
drop them.

Verified secure when written. Requires Postgres; skips on SQLite.
"""
from tests.session_cookies import access_token as _session_access_token, session_tokens as _session_tokens
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="runtime session-revocation guard requires Postgres",
    ),
]

from sqlalchemy import text
from fastapi.testclient import TestClient

from app.core.security import get_password_hash
from app.db.database import SessionLocal
from app.main import app

PWD = "SessRevoke123!"
SLUG = "sessrevoke"
PHONE = "+998958000003"
PROTECTED = "/api/patients/me"


@pytest.fixture
def user_id():
    from app.models.clinic import Clinic
    from app.models.user import User
    from app.models.patient import Patient

    db = SessionLocal()
    c = Clinic(slug=SLUG, name=SLUG)
    db.add(c)
    db.flush()
    u = User(role="patient", is_active=True, hashed_password=get_password_hash(PWD))
    u.phone = PHONE
    u.full_name = "Pat"
    db.add(u)
    db.flush()
    db.add(Patient(clinic_id=c.id, user_id=u.id, enrollment_status="active", diagnosis="dx"))
    db.commit()
    uid = u.id
    db.close()
    return uid


def _login():
    c = TestClient(app)
    r = c.post("/api/auth/login", json={"phone": PHONE, "password": PWD}, headers={"X-Clinic-Slug": SLUG})
    assert r.status_code == 200, r.text[:150]
    c.cookies.clear()  # force header (Bearer) auth, no cookie fallback
    # W-11: the web service keeps the session in HttpOnly cookies only; read it from them.
    return c, _session_tokens(r)


def _hdr(tok):
    return {"Authorization": f"Bearer {tok}", "X-Clinic-Slug": SLUG}


def _set_active(uid, active):
    d = SessionLocal()
    d.execute(text("UPDATE users SET is_active=:a WHERE id=:i"), {"a": active, "i": uid})
    d.commit()
    d.close()


def test_token_carries_sid_and_works(user_id):
    c, tok = _login()
    import base64
    import json

    body = tok["access_token"].split(".")[1]
    body += "=" * (-len(body) % 4)
    assert "sid" in json.loads(base64.urlsafe_b64decode(body)), "access token must carry a session id"
    assert c.get(PROTECTED, headers=_hdr(tok["access_token"])).status_code == 200


def test_token_rejected_after_logout(user_id):
    c, tok = _login()
    assert c.post("/api/auth/logout", headers=_hdr(tok["access_token"])).status_code == 200
    # the SAME still-unexpired access token must now be rejected (session revoked)
    assert c.get(PROTECTED, headers=_hdr(tok["access_token"])).status_code == 401


def test_token_rejected_after_deactivation(user_id):
    c, tok = _login()
    _set_active(user_id, False)
    try:
        assert c.get(PROTECTED, headers=_hdr(tok["access_token"])).status_code == 403
    finally:
        _set_active(user_id, True)


def test_refresh_reuse_kills_session_chain(user_id):
    c, tok = _login()
    old_refresh = tok["refresh_token"]
    r = c.post("/api/auth/refresh", json={"refresh_token": old_refresh}, headers={"X-Clinic-Slug": SLUG})
    assert r.status_code == 200
    new_access = _session_access_token(r)
    assert c.get(PROTECTED, headers=_hdr(new_access)).status_code == 200
    # replay the already-rotated refresh token: reuse must be detected (401)...
    assert c.post("/api/auth/refresh", json={"refresh_token": old_refresh},
                  headers={"X-Clinic-Slug": SLUG}).status_code == 401
    # ...and the whole session chain revoked, so the new access token is now dead
    assert c.get(PROTECTED, headers=_hdr(new_access)).status_code == 401


def test_token_rejected_after_gdpr_deactivation(user_id):
    c, tok = _login()
    d = SessionLocal()
    d.execute(text("UPDATE users SET is_active=false, hashed_password='DELETED_GDPR' WHERE id=:i"),
              {"i": user_id})
    d.commit()
    d.close()
    try:
        assert c.get(PROTECTED, headers=_hdr(tok["access_token"])).status_code in (401, 403)
    finally:
        _set_active(user_id, True)
