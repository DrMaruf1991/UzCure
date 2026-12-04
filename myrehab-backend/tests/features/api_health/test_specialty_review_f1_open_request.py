"""F1: a specialty change request stays open until the system admin resolves it.

External review (GPT-6 Astra, b343f29a) finding 1, reproduced on Postgres through the real
code. The open request was inferred from "the newest audit row is pending_review", so ANY
later audit closed it: the automatic confirmation of the doctor's previous pending choice
appended a row and the requested change vanished from the doctor payload, the system
admin's queue and review (404) without anyone approving or rejecting it.

Requires Postgres; skips on SQLite.
"""

import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="specialty review journey requires Postgres",
    ),
]

from tests.features.api_health._specialty_world import (  # noqa: E402
    SYSTEM_ADMIN,
    audits,
    build_world,
    declare_as,
    doctor_row,
    login,
    set_membership,
)

DOCTOR = "+998955310001"


@pytest.fixture
def world():
    # Verified by the system admin, choice still pending: the clinic has not approved yet.
    return build_world(
        {
            DOCTOR: {
                "verified": True,
                "membership": "invited",
                "specialty": "neurology",
                "status": "pending",
            }
        }
    )


def _queue(admin, headers):
    response = admin.get("/api/admin/doctors/specialty-reviews", headers=headers)
    assert response.status_code == 200, response.text[:300]
    return response.json()


def test_an_automatic_confirmation_leaves_the_requested_change_open(world):
    uid = world[DOCTOR]
    asked = declare_as(uid, "cardiology")
    assert asked["status"] == "specialty_change_requires_review"

    # The clinic approves; the doctor's next request confirms the pending neurology.
    set_membership(uid, "active")
    client, headers = login(DOCTOR)
    profession = client.get("/api/eb-feed/profession", headers=headers).json()
    assert profession["status"] == "verified"
    assert any(a.reason == "auto_confirmed_by_system_admin_policy" for a in audits(uid))

    # The request nobody resolved is still there, everywhere it is read.
    assert profession["pending_change"] is not None, profession
    assert profession["pending_change"]["specialty"] == "cardiology"
    admin, admin_headers = login(SYSTEM_ADMIN)
    assert [d["doctor_user_id"] for d in _queue(admin, admin_headers)["doctors"]] == [uid]

    approved = admin.post(
        f"/api/admin/doctors/{uid}/specialty/review", json={"approve": True}, headers=admin_headers
    )
    assert approved.status_code == 200, approved.text[:300]
    assert approved.json()["specialty"] == "cardiology"
    assert _queue(admin, admin_headers)["doctors"] == []


def test_a_rejection_closes_the_request_and_keeps_the_specialty(world):
    uid = world[DOCTOR]
    set_membership(uid, "active")
    declare_as(uid, "cardiology")
    admin, admin_headers = login(SYSTEM_ADMIN)
    rejected = admin.post(
        f"/api/admin/doctors/{uid}/specialty/review",
        json={"approve": False, "reason": "not supported by credentials"},
        headers=admin_headers,
    )
    assert rejected.status_code == 200, rejected.text[:300]
    assert doctor_row(uid).specialty == "neurology"
    assert _queue(admin, admin_headers)["doctors"] == []
    again = admin.post(
        f"/api/admin/doctors/{uid}/specialty/review", json={"approve": True}, headers=admin_headers
    )
    assert again.status_code == 404, again.text[:300]


def test_a_newer_request_replaces_the_older_one(world):
    uid = world[DOCTOR]
    set_membership(uid, "active")
    declare_as(uid, "cardiology")
    declare_as(uid, "rheumatology")
    admin, admin_headers = login(SYSTEM_ADMIN)
    doctors = _queue(admin, admin_headers)["doctors"]
    assert [d["pending_specialty_change"]["specialty"] for d in doctors] == ["rheumatology"]
    approved = admin.post(
        f"/api/admin/doctors/{uid}/specialty/review", json={"approve": True}, headers=admin_headers
    )
    assert approved.json()["specialty"] == "rheumatology"
    assert _queue(admin, admin_headers)["doctors"] == []


def test_a_system_admin_assignment_resolves_the_open_request(world):
    uid = world[DOCTOR]
    set_membership(uid, "active")
    declare_as(uid, "cardiology")
    admin, admin_headers = login(SYSTEM_ADMIN)
    assigned = admin.put(
        f"/api/admin/doctors/{uid}/specialty", json={"specialty": "urology"}, headers=admin_headers
    )
    assert assigned.status_code == 200, assigned.text[:300]
    assert _queue(admin, admin_headers)["doctors"] == []
