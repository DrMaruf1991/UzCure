"""Every "doctors" count built from clinic memberships counts doctors only.

Defect (coord/requests/backend-o4-clinics-network-doctor-count.md): clinic administrators
hold rows in doctor_clinic_memberships too. The system admin's clinic network
(admin.py _build_clinics_overview), the clinic list (clinics.py list_clinics: per-clinic
active_doctors and total_active_doctors) and the clinic usage stats (clinics.py
get_clinic_stats: doctors, doctors_remaining) counted every active membership, so they
disagreed with the clinic's own statistics (clinic_admin.py get_clinic_stats, which counts
active doctor-role users).

Contract: a doctor count is active memberships whose user is an active doctor-role user;
the network also reports clinic_admin_count. Requires Postgres; skips on SQLite.
"""

from tests.session_cookies import access_token as _session_access_token
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="clinic doctor count journey requires Postgres",
    ),
]

from fastapi.testclient import TestClient

from app.core.security import get_password_hash
from app.db.database import SessionLocal
from app.main import app

PWD = "DoctorCount123!"
SLUG = "doctor_count"
SYSTEM_ADMIN, CLINIC_ADMIN = "+998955600001", "+998955600002"


@pytest.fixture
def world():
    from app.models.clinic import Clinic
    from app.models.doctor import Doctor
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.user import User

    db = SessionLocal()
    clinic = Clinic(slug=SLUG, name=SLUG, city="Tashkent", max_doctors=3)
    db.add(clinic)
    db.flush()
    phones = iter(f"+99895560{n:04d}" for n in range(10, 99))

    def member(role, *, status="active", active=True, phone=None):
        row = User(role=role, is_active=active, hashed_password=get_password_hash(PWD))
        row.phone = phone or next(phones)
        row.full_name = f"O-INT {role}"
        db.add(row)
        db.flush()
        if role == "doctor":
            db.add(Doctor(user_id=row.id, is_verified=True, specialty="neurology"))
        db.add(DoctorClinicMembership(doctor_user_id=row.id, clinic_id=clinic.id, status=status))
        return row

    db.add(
        User(
            role="admin",
            is_active=True,
            hashed_password=get_password_hash(PWD),
            phone=SYSTEM_ADMIN,
            full_name="O-INT admin",
        )
    )
    member("clinic_admin", phone=CLINIC_ADMIN)
    member("doctor")
    member("doctor")
    member("doctor", status="invited")  # not active
    member("doctor", active=False)  # deactivated account
    db.commit()
    clinic_id = clinic.id
    db.close()
    return clinic_id


def _session(phone):
    client = TestClient(app)
    response = client.post(
        "/api/auth/login", json={"phone": phone, "password": PWD}, headers={"X-Clinic-Slug": SLUG}
    )
    assert response.status_code == 200, (phone, response.text[:200])
    client.cookies.clear()
    return client, {
        "Authorization": f"Bearer {_session_access_token(response)}",
        "X-Clinic-Slug": SLUG,
    }


def test_every_doctor_count_agrees_with_the_clinic_own_statistics(world):
    clinic_admin, clinic_headers = _session(CLINIC_ADMIN)
    own = clinic_admin.get("/api/clinic/stats", headers=clinic_headers)
    assert own.status_code == 200, own.text[:200]
    assert own.json()["total_doctors"] == 2

    admin, headers = _session(SYSTEM_ADMIN)

    network = admin.get("/api/admin/clinics/network?limit=100", headers=headers).json()
    (item,) = [c for c in network["clinics"] if c["clinic_id"] == world]
    listing = admin.get("/api/admin/clinics?limit=200", headers=headers).json()
    (row,) = [c for c in listing["clinics"] if c["id"] == world]
    stats = admin.get(f"/api/admin/clinics/{world}/stats", headers=headers).json()["stats"]

    observed = {
        "network.doctor_count": item["doctor_count"],
        "network.clinic_admin_count": item.get("clinic_admin_count"),
        "network.summary.total_doctors": network["summary"]["total_doctors"],
        "list.active_doctors": row["active_doctors"],
        "list.total_active_doctors": listing["total_active_doctors"],
        "stats.doctors": stats["doctors"],
        "stats.doctors_remaining": stats["limits"]["doctors_remaining"],
    }
    assert observed == {
        "network.doctor_count": 2,
        "network.clinic_admin_count": 1,
        "network.summary.total_doctors": 2,
        "list.active_doctors": 2,
        "list.total_active_doctors": 2,
        "stats.doctors": 2,
        "stats.doctors_remaining": 1,
    }
