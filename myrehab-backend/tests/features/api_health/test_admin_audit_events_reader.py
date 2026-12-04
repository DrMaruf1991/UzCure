"""The system admin can read the governed administrative audit trail.

Defect (coord/requests/backend-o4-audit-logs-reader.md): every privileged mutation and
sign-in writes `audit_logs` (app/services/admin_audit.py), but no route returned those
rows — GET /api/admin/audit/events and GET /api/audit/logs both read the AI generation
audit (AIAuditLog). The admin audit page could not show who changed what.

Contract proven here, on Postgres through the real app:
- GET /api/admin/audit/admin-events, system admin only (clinic admin and doctor 403);
- a real clinic update by the system admin appears with actor, role, resource, action;
- timestamps are UTC instants (the column is `timestamp without time zone` holding the
  database session's wall time; this database runs Asia/Tashkent, so reading it as UTC
  would be five hours late);
- no ip_address, and `detail` only through a server-side allowlist (free-text reasons
  never leave the server);
- filters, paging and newest-first ordering.

Requires Postgres; skips on SQLite.
"""

from tests.session_cookies import access_token as _session_access_token
import os
from datetime import datetime, timedelta, timezone

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="admin audit reader journey requires Postgres",
    ),
]

from fastapi.testclient import TestClient

from app.core.security import get_password_hash
from app.db.database import SessionLocal
from app.main import app

PWD = "AuditRead123!"
SLUG = "audit_read"
SYSTEM_ADMIN, CLINIC_ADMIN, DOCTOR = "+998955400001", "+998955400002", "+998955400003"
URL = "/api/admin/audit/admin-events"


@pytest.fixture
def world():
    from app.models.clinic import Clinic
    from app.models.doctor import Doctor
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.user import User

    db = SessionLocal()
    clinic = Clinic(slug=SLUG, name=SLUG)
    db.add(clinic)
    db.flush()

    def user(phone, role):
        row = User(role=role, is_active=True, hashed_password=get_password_hash(PWD))
        row.phone = phone
        row.full_name = f"O-INT {role}"
        db.add(row)
        db.flush()
        return row

    admin = user(SYSTEM_ADMIN, "admin")
    clinic_admin = user(CLINIC_ADMIN, "clinic_admin")
    db.add(
        DoctorClinicMembership(doctor_user_id=clinic_admin.id, clinic_id=clinic.id, status="active")
    )
    doctor = user(DOCTOR, "doctor")
    db.add(Doctor(user_id=doctor.id, is_verified=True, specialty="neurology"))
    db.add(DoctorClinicMembership(doctor_user_id=doctor.id, clinic_id=clinic.id, status="active"))
    db.commit()
    ids = {"clinic": clinic.id, "admin": admin.id, "clinic_admin": clinic_admin.id}
    db.close()
    return ids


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


def test_a_clinic_update_is_attributed_to_the_system_admin(world):
    admin, headers = _session(SYSTEM_ADMIN)
    before = datetime.now(timezone.utc)
    updated = admin.put(
        f"/api/admin/clinics/{world['clinic']}", json={"city": "Samarkand"}, headers=headers
    )
    assert updated.status_code == 200, updated.text[:200]

    response = admin.get(URL, params={"event_type": "admin.clinic.update"}, headers=headers)

    assert response.status_code == 200, response.text[:300]
    body = response.json()
    assert (body["total"], body["page"], body["limit"]) == (1, 1, 50)
    (event,) = body["events"]
    assert event["event_type"] == "admin.clinic.update"
    assert (event["actor_id"], event["actor_role"]) == (world["admin"], "admin")
    assert (event["resource_type"], event["resource_id"]) == ("clinic", str(world["clinic"]))
    assert (event["action"], event["success"]) == ("update", True)
    assert event["clinic_id"] == world["clinic"]
    assert "ip_address" not in event
    stamp = datetime.fromisoformat(event["timestamp"])
    assert stamp.utcoffset() == timedelta(0), event["timestamp"]
    assert (
        before - timedelta(seconds=5) <= stamp <= datetime.now(timezone.utc) + timedelta(seconds=5)
    ), (before, event["timestamp"])


def test_detail_leaves_the_server_only_through_the_allowlist(world):
    from app.models.audit_log import AuditLog

    db = SessionLocal()
    db.add(
        AuditLog(
            event_type="admin.join_request.review",
            actor_id=world["clinic_admin"],
            actor_role="clinic_admin",
            resource_type="join_request",
            resource_id="77",
            action="review",
            detail="clinic_id=12 approved=False reason=Patient Aliyev Bobur refused, phone +998901112233",
            ip_address="203.0.113.9",
            success="false",
        )
    )
    db.commit()
    db.close()
    admin, headers = _session(SYSTEM_ADMIN)

    response = admin.get(
        URL, params={"actor_role": "clinic_admin", "success": "false"}, headers=headers
    )

    assert response.status_code == 200, response.text[:300]
    (event,) = response.json()["events"]
    assert event["detail_redacted"] == {"clinic_id": "12", "approved": "False"}
    assert event["clinic_id"] == 12
    assert event["success"] is False
    text = response.text
    for secret in ("Aliyev", "+998901112233", "203.0.113.9", "reason"):
        assert secret not in text


def test_filters_paging_and_order(world):
    admin, headers = _session(SYSTEM_ADMIN)
    for city in ("A", "B", "C"):
        assert (
            admin.put(
                f"/api/admin/clinics/{world['clinic']}", json={"city": city}, headers=headers
            ).status_code
            == 200
        )

    page = admin.get(
        URL,
        params={"resource_type": "clinic", "resource_id": str(world["clinic"]), "limit": 2},
        headers=headers,
    ).json()
    assert page["total"] == 3 and len(page["events"]) == 2
    second = admin.get(
        URL,
        params={
            "resource_type": "clinic",
            "resource_id": str(world["clinic"]),
            "limit": 2,
            "page": 2,
        },
        headers=headers,
    ).json()
    ids = [e["id"] for e in page["events"] + second["events"]]
    assert ids == sorted(ids, reverse=True) and len(set(ids)) == 3

    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    later = admin.get(URL, params={"date_from": future}, headers=headers).json()
    assert later["total"] == 0
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    recent = admin.get(
        URL, params={"date_from": past, "event_type": "admin.clinic.update"}, headers=headers
    ).json()
    assert recent["total"] == 3
    earlier = admin.get(URL, params={"date_to": past}, headers=headers).json()
    assert earlier["total"] == 0

    assert admin.get(URL, params={"limit": 201}, headers=headers).status_code == 422


@pytest.mark.parametrize("phone", [CLINIC_ADMIN, DOCTOR])
def test_only_the_system_admin_reads_the_trail(world, phone):
    client, headers = _session(phone)
    assert client.get(URL, headers=headers).status_code == 403
