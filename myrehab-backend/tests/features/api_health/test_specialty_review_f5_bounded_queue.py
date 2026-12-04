"""F5: the specialty review queue and the doctor lists read a bounded page, not the history.

External review finding 5, executed on Postgres. GET /admin/doctors/specialty-reviews
fetched every audited doctor id, loaded every audit row of all of them into ORM objects to
keep the newest in Python, loaded every matching doctor, sorted in Python and answered
page=1 with limit=len(result). The ordinary doctor lists loaded the whole audit history of
the doctors on the page. The work grew with accumulated history, not with the page.

The ORM `load` event counts the DoctorSpecialtyAudit rows each request materializes.

Requires Postgres; skips on SQLite.
"""

import os

import pytest
from sqlalchemy import event

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="specialty review queue journey requires Postgres",
    ),
]

from app.db.database import SessionLocal  # noqa: E402
from tests.features.api_health._specialty_world import (  # noqa: E402
    SYSTEM_ADMIN,
    build_world,
    declare_as,
    login,
)

DOCTORS = ["+998955350001", "+998955350002", "+998955350003"]
HISTORY = 40


@pytest.fixture
def world():
    from app.models.doctor import Doctor, DoctorSpecialtyAudit

    ids = build_world(
        {
            phone: {
                "verified": True,
                "membership": "active",
                "specialty": "neurology",
                "status": "verified",
            }
            for phone in DOCTORS
        }
    )
    db = SessionLocal()
    first = db.query(Doctor).filter(Doctor.user_id == ids[DOCTORS[0]]).one()
    for _ in range(HISTORY):
        db.add(
            DoctorSpecialtyAudit(
                doctor_id=first.id,
                changed_by_user_id=ids["admin"],
                previous_specialty="neurology",
                requested_specialty="neurology",
                previous_status="verified",
                resulting_status="verified",
                reason="assigned_by_system_admin",
            )
        )
    db.commit()
    db.close()
    for specialty, phone in zip(["cardiology", "urology", "oncology"], DOCTORS):
        assert declare_as(ids[phone], specialty)["status"] == "specialty_change_requires_review"
    return ids


@pytest.fixture
def loaded_audits():
    from app.models.doctor import DoctorSpecialtyAudit

    counter = {"n": 0}

    def count(target, context):
        counter["n"] += 1

    event.listen(DoctorSpecialtyAudit, "load", count)
    yield counter
    event.remove(DoctorSpecialtyAudit, "load", count)


def test_the_queue_pages_and_reads_only_its_page(world, loaded_audits):
    admin, headers = login(SYSTEM_ADMIN)

    loaded_audits["n"] = 0
    first = admin.get("/api/admin/doctors/specialty-reviews?page=1&limit=2", headers=headers)
    assert first.status_code == 200, first.text[:300]
    body = first.json()
    assert (body["total"], body["page"], body["limit"], body["total_pages"]) == (3, 1, 2, 2)
    assert len(body["doctors"]) == 2
    assert loaded_audits["n"] <= 2, loaded_audits

    second = admin.get(
        "/api/admin/doctors/specialty-reviews?page=2&limit=2", headers=headers
    ).json()
    assert len(second["doctors"]) == 1
    listed = [d["doctor_user_id"] for d in body["doctors"] + second["doctors"]]
    # Oldest request first, every open request exactly once.
    assert listed == [world[phone] for phone in DOCTORS]


def test_a_doctor_list_page_reads_only_the_open_requests_of_its_page(world, loaded_audits):
    admin, headers = login(SYSTEM_ADMIN)
    loaded_audits["n"] = 0
    page = admin.get("/api/admin/doctors/verified?page=1&limit=4", headers=headers)
    assert page.status_code == 200, page.text[:300]
    doctors = page.json()["doctors"]
    assert {d["doctor_user_id"] for d in doctors} >= {world[phone] for phone in DOCTORS}, doctors
    assert all(
        d["pending_specialty_change"] for d in doctors if d["doctor_user_id"] in world.values()
    )
    assert loaded_audits["n"] <= 4, loaded_audits


def test_the_queue_echoes_the_requested_limit_even_when_everything_fits(world):
    """OPUS-4 live evidence on c6660a3c: ?limit=5 answered "limit": 1 (the result size)."""
    admin, headers = login(SYSTEM_ADMIN)
    body = admin.get("/api/admin/doctors/specialty-reviews?limit=5", headers=headers).json()
    assert (body["total"], body["page"], body["limit"], body["total_pages"]) == (3, 1, 5, 1)
    assert set(body) == {"total", "page", "limit", "total_pages", "doctors"}
    assert all(d["pending_specialty_change"]["requested_at"] for d in body["doctors"])
