"""Regression: support WebSocket must resolve clinic server-side and enforce
the authenticated user's clinic access (SEC-001).

Before the fix the WS accepted clinic_id from the client query string and passed
it straight into conversation creation with no membership check, so a user could
create a support conversation in any clinic. These tests exercise the REAL
WebSocket endpoint end-to-end and assert both directions:

  * a cross-tenant attempt is rejected and leaks no conversation, and
  * a legitimate same-clinic connection is accepted and creates exactly one.
"""

from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.db.database import Base, engine, SessionLocal
import app.models  # noqa: F401 -- register models on Base.metadata
from app.models.user import User
from app.models.user_session import UserSession
from app.models.clinic import Clinic
from app.models.patient import Patient
from app.models.nurse_visit import NurseVisit
from app.models.support import SupportConversation, SupportMessage
from app.api.endpoints import support as support_ep
from app.core.security import create_access_token


def _sqlite_buildable(table) -> bool:
    for col in table.columns:
        if type(col.type).__name__ in ("ARRAY", "UUID", "JSONB", "INET", "TSVECTOR"):
            return False
    return True


@pytest.fixture(scope="module")
def support_client():
    for table in Base.metadata.sorted_tables:
        if _sqlite_buildable(table):
            table.create(bind=engine, checkfirst=True)
    app = FastAPI()
    app.include_router(support_ep.router, prefix="/api/support")
    return TestClient(app)


@pytest.fixture()
def tenant_seed():
    db = SessionLocal()
    db.query(SupportMessage).delete()
    db.query(SupportConversation).delete()
    db.query(NurseVisit).delete()
    db.query(Patient).delete()
    db.query(UserSession).delete()
    db.query(User).delete()
    db.query(Clinic).delete()
    db.commit()

    clinic_a = Clinic(slug="clinic-a", name="Clinic A", is_active=True)
    clinic_b = Clinic(slug="clinic-b", name="Clinic B", is_active=True)
    clinic_default = Clinic(slug="default", name="Default", is_active=True)
    db.add_all([clinic_a, clinic_b, clinic_default])
    db.commit()
    for c in (clinic_a, clinic_b, clinic_default):
        db.refresh(c)

    user = User(role="patient", hashed_password="x", is_active=True)
    db.add(user)
    db.commit()
    db.refresh(user)
    patient_a = Patient(user_id=user.id, clinic_id=clinic_a.id, enrollment_status="active")
    patient_b = Patient(clinic_id=clinic_b.id, enrollment_status="active")
    nurse = User(role="nurse", hashed_password="x", is_active=True)
    unassigned_nurse = User(role="nurse", hashed_password="x", is_active=True)
    db.add_all([patient_a, patient_b, nurse, unassigned_nurse])
    db.flush()
    db.add_all(
        [
            NurseVisit(
                patient_id=patient_a.id,
                patient_name="Patient A",
                patient_address="Address A",
                visit_type="patronage",
                scheduled_date=date.today(),
                scheduled_time="09:00",
                assigned_nurse="Assigned Nurse",
                assigned_nurse_user_id=nurse.id,
            ),
            NurseVisit(
                patient_id=patient_b.id,
                patient_name="Patient B",
                patient_address="Address B",
                visit_type="patronage",
                scheduled_date=date.today(),
                scheduled_time="10:00",
                assigned_nurse="Assigned Nurse",
                assigned_nurse_user_id=nurse.id,
            ),
        ]
    )
    session = UserSession(
        user_id=user.id,
        token_hash="test-session",
        is_active=True,
        created_at=datetime.now(timezone.utc),
        last_seen_at=datetime.now(timezone.utc),
        expires_at=datetime.now(timezone.utc) + timedelta(days=1),
    )
    db.add(session)
    nurse_session = UserSession(
        user_id=nurse.id,
        token_hash="test-nurse-session",
        is_active=True,
        created_at=datetime.now(timezone.utc),
        last_seen_at=datetime.now(timezone.utc),
        expires_at=datetime.now(timezone.utc) + timedelta(days=1),
    )
    db.add(nurse_session)
    db.commit()
    db.refresh(session)
    db.refresh(nurse_session)

    ids = {
        "user_id": user.id,
        "session_id": session.id,
        "clinic_a": clinic_a.id,
        "clinic_b": clinic_b.id,
        "nurse_user_id": nurse.id,
        "nurse_session_id": nurse_session.id,
        "unassigned_nurse_id": unassigned_nurse.id,
    }
    db.close()
    return ids


def test_cross_clinic_ws_attempt_is_rejected(support_client, tenant_seed):
    token = create_access_token(
        subject=str(tenant_seed["user_id"]),
        role="patient",
        sid=str(tenant_seed["session_id"]),
        current_clinic_id=tenant_seed["clinic_a"],
    )
    rejected = False
    try:
        with support_client.websocket_connect(
            f"/api/support/ws?token={token}",
            headers={"x-clinic-slug": "clinic-b"},
        ) as ws:
            ws.receive_json()
    except Exception:
        rejected = True

    assert rejected, "cross-clinic WebSocket connection must be rejected"

    db = SessionLocal()
    leaked = (
        db.query(SupportConversation)
        .filter(SupportConversation.clinic_id == tenant_seed["clinic_b"])
        .count()
    )
    db.close()
    assert leaked == 0, "no conversation may be created in the unauthorized clinic"


def test_same_clinic_ws_is_accepted(support_client, tenant_seed):
    token = create_access_token(
        subject=str(tenant_seed["user_id"]),
        role="patient",
        sid=str(tenant_seed["session_id"]),
        current_clinic_id=tenant_seed["clinic_a"],
    )
    accepted = False
    with support_client.websocket_connect(
        f"/api/support/ws?token={token}",
        headers={"x-clinic-slug": "clinic-a"},
    ) as ws:
        accepted = True
        ws.close()

    db = SessionLocal()
    created = (
        db.query(SupportConversation)
        .filter(SupportConversation.clinic_id == tenant_seed["clinic_a"])
        .count()
    )
    db.close()
    assert accepted, "legitimate same-clinic connection must be accepted"
    assert created == 1, "exactly one conversation in the authorized clinic"


def test_connected_socket_closes_before_mutation_after_session_revocation(
    support_client, tenant_seed
):
    token = create_access_token(
        subject=str(tenant_seed["user_id"]),
        role="patient",
        sid=str(tenant_seed["session_id"]),
        current_clinic_id=tenant_seed["clinic_a"],
    )
    with support_client.websocket_connect(
        f"/api/support/ws?token={token}",
        headers={"x-clinic-slug": "clinic-a"},
    ) as ws:
        db = SessionLocal()
        session = db.query(UserSession).filter(UserSession.id == tenant_seed["session_id"]).one()
        session.revoked_at = datetime.now(timezone.utc)
        db.commit()
        db.close()

        ws.send_json({"type": "send", "content": "must never persist"})
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()

    db = SessionLocal()
    leaked = db.query(SupportMessage).filter(SupportMessage.content == "must never persist").count()
    db.close()
    assert leaked == 0


def test_unassigned_nurse_has_no_clinic_access(tenant_seed):
    from app.api.deps.tenant import build_user_clinic_access_context

    db = SessionLocal()
    nurse = db.query(User).filter(User.id == tenant_seed["unassigned_nurse_id"]).one()
    clinic = db.query(Clinic).filter(Clinic.id == tenant_seed["clinic_b"]).one()
    context = build_user_clinic_access_context(db, nurse, clinic)
    db.close()
    assert context["has_access"] is False


def test_nurse_token_bound_to_other_clinic_is_rejected(support_client, tenant_seed):
    token = create_access_token(
        subject=str(tenant_seed["nurse_user_id"]),
        role="nurse",
        sid=str(tenant_seed["nurse_session_id"]),
        current_clinic_id=tenant_seed["clinic_a"],
    )
    with pytest.raises(Exception):
        with support_client.websocket_connect(
            f"/api/support/ws?token={token}",
            headers={"x-clinic-slug": "clinic-b"},
        ) as ws:
            ws.receive_json()

    db = SessionLocal()
    leaked = (
        db.query(SupportConversation)
        .filter(
            SupportConversation.user_id == tenant_seed["nurse_user_id"],
            SupportConversation.clinic_id == tenant_seed["clinic_b"],
        )
        .count()
    )
    db.close()
    assert leaked == 0
