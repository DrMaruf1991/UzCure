"""F4: an unchanged resubmission never downgrades a confirmed specialty.

External review finding 4, reproduced on Postgres. The system admin assigns a specialty
without requiring a qualifying clinic membership, so it is verified while the automatic
confirmation conditions are false. The doctor re-saving the same specialty recomputed the
status from those conditions ("pending"), and because that differed from "verified" the
no-op guard did not return: an audit was written, the version bumped and the confirmed
specialty became pending again.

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
)

DOCTOR = "+998955340001"


@pytest.fixture
def world():
    return build_world({DOCTOR: {"verified": True, "membership": "invited"}})


def _assign(uid, specialty):
    admin, headers = login(SYSTEM_ADMIN)
    response = admin.put(
        f"/api/admin/doctors/{uid}/specialty", json={"specialty": specialty}, headers=headers
    )
    assert response.status_code == 200, response.text[:300]
    return admin, headers


def test_resaving_the_confirmed_specialty_changes_nothing(world):
    uid = world[DOCTOR]
    _assign(uid, "neurology")
    before, before_audits = doctor_row(uid), len(audits(uid))
    assert before.specialty_status == "verified"

    result = declare_as(uid, "neurology")

    after = doctor_row(uid)
    assert result["status"] == "saved"
    assert after.specialty_status == "verified"
    assert after.specialty_version == before.specialty_version
    assert after.specialty_confirmed_at == before.specialty_confirmed_at
    assert len(audits(uid)) == before_audits


def test_resaving_leaves_an_open_request_open(world):
    uid = world[DOCTOR]
    admin, headers = _assign(uid, "neurology")
    assert declare_as(uid, "cardiology")["status"] == "specialty_change_requires_review"
    declare_as(uid, "neurology")
    queue = admin.get("/api/admin/doctors/specialty-reviews", headers=headers).json()
    assert [d["pending_specialty_change"]["specialty"] for d in queue["doctors"]] == ["cardiology"]
