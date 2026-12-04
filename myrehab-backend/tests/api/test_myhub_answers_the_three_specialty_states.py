"""MyHub's four content surfaces, across the three states a doctor can be in.

The C[MyHub] row was graded a defect on a browser audit that found "4 failed
network responses plus console errors" on /dashboard/news, against a contract of
zero. Run at the API instead of through a browser, those four reproduce exactly
-- and they are a gate doing its job, not a surface that is broken.

A doctor is in one of three states, and MyHub answers each differently:

    no specialty chosen      428 SPECIALTY_REQUIRED      on all six calls
    chosen, not verified     409 verified_specialty_required on the FOUR
                             content calls; stats and profile answer 200
    verified                 200 on all six

The middle state is the audit's four. It is not the endpoints failing: MyHub
content is scoped to a verified specialty (app/services/myhub_scope.py), and a
doctor whose specialty nobody has verified has no scope to read within.

WHAT THIS FILE DOES NOT PROVE: that the SCREEN handles those answers well. The
page fires all five content requests on mount regardless of state, so an
unverified doctor's browser does log four failed responses whatever the server
intends by them. Whether that renders as "awaiting verification" or as a broken
page is a frontend question and is not settled here. What is settled is that the
API serves all four surfaces correctly the moment a specialty is verified, so
the backend is not what the audit found.

Requires Postgres.
"""
from tests.session_cookies import access_token as _session_access_token
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "postgresql" not in os.environ.get("TEST_DATABASE_URL", ""),
        reason="needs the real clinic/user/doctor foreign keys",
    ),
]

from fastapi.testclient import TestClient

from app.core.security import get_password_hash
from tests.support import throwaway_password
from app.db.database import SessionLocal
from app.main import app as web_app

PWD = throwaway_password()

# The five calls /dashboard/news fires on mount, plus the profile read it needs
# to decide what to show. CONTENT is the four the audit counted.
CONTENT = [
    "/api/doctor/education/journal-feed?limit=8",
    "/api/doctor/education/clinical-cases?limit=6",
    "/api/doctor/education/cme/events?limit=6",
    "/api/doctor/education/board-questions?limit=6",
]
UNGATED = ["/api/doctor/education/stats", "/api/doctors/me/profile"]


def _doctor(slug, phone, specialty=None, status=None):
    """A doctor in one of the three states, and a client logged in as them."""
    from app.models.clinic import Clinic
    from app.models.doctor import Doctor
    from app.models.user import User

    db = SessionLocal()
    try:
        clinic = Clinic(slug=slug, name=f"MyHub {slug}")
        db.add(clinic)
        db.flush()
        user = User(role="doctor", is_active=True, hashed_password=get_password_hash(PWD))
        user.phone = phone
        user.full_name = "MyHub Doctor"
        db.add(user)
        db.flush()
        if specialty is not None:
            db.add(Doctor(user_id=user.id, specialty=specialty, specialty_status=status))
        db.commit()
    finally:
        db.close()

    client = TestClient(web_app)
    r = client.post(
        "/api/auth/login", json={"phone": phone, "password": PWD}, headers={"X-Clinic-Slug": slug}
    )
    assert r.status_code == 200, r.text[:200]
    client.cookies.clear()
    return client, {
        "Authorization": f"Bearer {_session_access_token(r)}",
        "X-Clinic-Slug": slug,
    }


def test_without_a_specialty_every_call_is_held_at_428():
    """The selection step, server-side, so no deep link walks past it."""
    client, headers = _doctor("myhub-none", "+998945400001")
    for path in CONTENT + UNGATED:
        r = client.get(path, headers=headers)
        assert r.status_code == 428, f"{path}: {r.status_code} {r.text[:140]}"
        assert r.json()["error"]["code"] == "SPECIALTY_REQUIRED"


def test_an_unverified_specialty_is_the_audits_four_failures():
    """Exactly four, and exactly the content calls. This is the reported defect."""
    client, headers = _doctor("myhub-pending", "+998945400002", "rehabilitation", "pending")

    refused = [p for p in CONTENT if client.get(p, headers=headers).status_code == 409]
    assert len(refused) == 4, f"expected the four content calls to be gated, got {refused}"

    for path in UNGATED:
        r = client.get(path, headers=headers)
        assert r.status_code == 200, (
            f"{path} answered {r.status_code}; stats and profile are what the screen "
            f"needs in order to say WHY the content is missing, so they must not be gated"
        )


def test_a_verified_specialty_serves_all_four_surfaces():
    """The half that matters: the screen is not broken, it is waiting."""
    client, headers = _doctor("myhub-verified", "+998945400003", "rehabilitation", "verified")
    for path in CONTENT + UNGATED:
        r = client.get(path, headers=headers)
        assert r.status_code == 200, f"{path}: {r.status_code} {r.text[:200]}"
