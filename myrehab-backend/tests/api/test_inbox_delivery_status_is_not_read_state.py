"""A delivery status must never be mistaken for "already read".

MEASURED ON PRODUCTION
----------------------

A doctor's inbox showed 411 unread items while the badge said 202:

    feed total (everything visible)               411
    feed unread_count                             411
    summary.notifications  (status=='pending')    202
    unread notification items in the feed         411
    MISMATCH: 209 unread notifications the badge does not count

Those 209 rows all carry ``status='queued'`` and all belong to doctors. The
largest group is 157 × ``plan_pending_approval`` — a doctor being told a plan
is waiting for their approval.

THE ROOT
--------

``Notification.status`` carries two unrelated lifecycles on one column:

    read delivery     pending -> read -> archived      patient / tier-1 rows
    push delivery     queued  -> sent                  doctor tier 2/3/4 rows,
                                                       written by
                                                       notification_router.py:875
                                                       (_write_doctor_notification,
                                                       whose docstring says
                                                       "Push status stays `queued`
                                                       until the cron job marks it
                                                       `sent`")

Three call sites tested ``status == "pending"`` as if it meant "unread", so
every row on the push lifecycle was silently classified as not-outstanding:

    inbox.py:257   summary.notifications   undercounts
    inbox.py:280   unread-count            undercounts
    inbox.py:324   mark-all-read           SKIPS the row entirely

The third is the worst: a doctor clicks "mark all read", the endpoint reports
success, and the unread items are still there with nothing to explain why.

WHY THE EXISTING TESTS PASSED
-----------------------------

``test_inbox_summary.py:159`` builds notifications with ``status="read" if read
else "pending"`` — only the two values the predicate happens to handle. The
fixture encoded the same assumption as the code, so it could never fail.

This test uses a delivery status instead. It fails before the fix on all three
call sites, and it is written against the *rule* — unread means not read — so a
future fourth status (``sent``, ``failed``, ``retrying``) is covered without
anyone remembering to add it to a list.

The production mark-all-read instance is deliberately NOT reproduced against
the live system: doing so would mark a real doctor's 202 notifications read.
"""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_clinic_id, get_current_user
from app.db.database import get_db
from app.main import app
from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.doctor_patient import DoctorPatient
from app.models.doctor_patient_assignment_event import DoctorPatientAssignmentEvent
from app.models.doctor_review import DoctorReview
from app.models.notification import Notification, NotificationPreference
from app.models.patient import Patient
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.user import User
from tests.fixture_schema import create_tables, drop_tables

TEST_DATABASE_URL = "sqlite://"
engine = create_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

TABLES = [
    Clinic.__table__,
    User.__table__,
    Doctor.__table__,
    DoctorReview.__table__,
    Patient.__table__,
    DoctorPatient.__table__,
    DoctorPatientAssignmentEvent.__table__,
    PatientEnrollmentEvent.__table__,
    NotificationPreference.__table__,
    Notification.__table__,
]

# Statuses the push pipeline writes. None of them means the doctor has read it.
DELIVERY_STATUSES = ["queued", "sent"]


@pytest.fixture
def db_session():
    create_tables(engine, TABLES)
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()
        drop_tables(engine, TABLES)


@pytest.fixture
def client(db_session):
    state = {"user": None, "clinic_id": 1}

    def override_get_db():
        yield db_session

    def override_get_current_clinic_id():
        return int(state["clinic_id"] or 1)

    def override_get_current_user():
        if state["user"] is None:
            raise HTTPException(status_code=401, detail="Unauthorized")
        return state["user"]

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_clinic_id] = override_get_current_clinic_id
    app.dependency_overrides[get_current_user] = override_get_current_user

    with TestClient(app) as test_client:

        def auth_as(user: User, *, clinic_id: int):
            state["user"] = SimpleNamespace(
                id=user.id, role=user.role, is_active=True, full_name=user.full_name
            )
            state["clinic_id"] = clinic_id

        yield test_client, auth_as

    app.dependency_overrides.clear()


def _seed(db_session):
    clinic = Clinic(name="A", slug="a", city="Tashkent", is_active=True)
    db_session.add(clinic)
    db_session.commit()
    db_session.refresh(clinic)

    doctor_user = User(role="doctor", is_active=True)
    patient_user = User(role="patient", is_active=True)
    db_session.add_all([doctor_user, patient_user])
    db_session.commit()

    patient = Patient(clinic_id=clinic.id, user_id=patient_user.id, enrollment_status="active")
    db_session.add(patient)
    db_session.add(Doctor(user_id=doctor_user.id, is_verified=True))
    db_session.flush()
    db_session.add(
        DoctorPatient(
            clinic_id=clinic.id,
            patient_id=patient.id,
            doctor_id=doctor_user.id,
            status="active",
            role="specialist",
        )
    )
    db_session.commit()
    return {"clinic": clinic, "doctor_user": doctor_user, "patient": patient}


def _notif(db_session, user_id, status, *, read_at=None):
    n = Notification(
        user_id=user_id,
        title="Plan awaiting approval",
        body="A plan needs your approval.",
        notification_type="plan_pending_approval",
        priority="high",
        status=status,
        read_at=read_at,
    )
    db_session.add(n)
    db_session.commit()
    return n


@pytest.mark.parametrize("status", DELIVERY_STATUSES)
def test_summary_counts_a_notification_on_the_push_lifecycle(client, db_session, status):
    """The badge must count an unread notification whatever its delivery state."""
    test_client, auth_as = client
    ctx = _seed(db_session)
    _notif(db_session, ctx["doctor_user"].id, status)

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic"].id)
    body = test_client.get("/api/inbox/summary").json()

    assert body["notifications"] == 1, (
        f"a notification with status={status!r} is unread in the feed but the "
        f"badge counted {body['notifications']} — the doctor sees a clear badge "
        f"over a non-empty inbox"
    )


@pytest.mark.parametrize("status", DELIVERY_STATUSES)
def test_unread_count_counts_a_notification_on_the_push_lifecycle(client, db_session, status):
    test_client, auth_as = client
    ctx = _seed(db_session)
    _notif(db_session, ctx["doctor_user"].id, status)

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic"].id)
    body = test_client.get("/api/inbox/unread-count").json()

    assert body["unread_count"] == 1, (
        f"status={status!r} is unread in the feed but unread-count returned "
        f"{body['unread_count']}"
    )


@pytest.mark.parametrize("status", DELIVERY_STATUSES)
def test_mark_all_read_actually_marks_a_notification_on_the_push_lifecycle(
    client, db_session, status
):
    """The worst instance: the button reports success and changes nothing."""
    test_client, auth_as = client
    ctx = _seed(db_session)
    n = _notif(db_session, ctx["doctor_user"].id, status)

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic"].id)
    result = test_client.post("/api/inbox/mark-all-read").json()
    assert result["notifications_updated"] == 1, (
        f"mark-all-read skipped the status={status!r} row and still reported "
        f"success — the doctor clicks it and the item stays unread"
    )

    db_session.refresh(n)
    assert n.read_at is not None

    after = test_client.get("/api/inbox/?status_filter=unread").json()
    assert after["total"] == 0, "the item is still unread after mark-all-read"


def test_summary_and_the_feed_never_disagree(client, db_session):
    """The invariant the production probe checks, as a unit test.

    Whatever mix of statuses exists, summary.notifications must equal the number
    of unread notification items the feed itself returns. This is the rule the
    three call sites have to share; it is what makes a future status safe.
    """
    test_client, auth_as = client
    ctx = _seed(db_session)
    doctor_id = ctx["doctor_user"].id

    _notif(db_session, doctor_id, "pending")
    _notif(db_session, doctor_id, "queued")
    _notif(db_session, doctor_id, "sent")
    _notif(db_session, doctor_id, "read", read_at=datetime.now(timezone.utc))
    _notif(db_session, doctor_id, "delivered")  # a status nobody has invented yet

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic"].id)
    summary = test_client.get("/api/inbox/summary").json()
    unread_feed = test_client.get("/api/inbox/?status_filter=unread").json()
    unread_notifs = sum(
        1 for i in unread_feed["items"] if i["source"] == "notification"
    )

    assert summary["notifications"] == unread_notifs == 4, (
        f"badge={summary['notifications']} feed={unread_notifs}; only the row "
        f"explicitly marked read should be excluded"
    )


def test_an_explicitly_read_notification_is_still_excluded(client, db_session):
    """The fix must not make everything unread — read still means read."""
    test_client, auth_as = client
    ctx = _seed(db_session)
    _notif(db_session, ctx["doctor_user"].id, "read", read_at=datetime.now(timezone.utc))
    # read_at set while the status is still a delivery value: the row was read,
    # and the delivery lifecycle simply never caught up. Reading wins.
    _notif(db_session, ctx["doctor_user"].id, "sent", read_at=datetime.now(timezone.utc))

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic"].id)
    assert test_client.get("/api/inbox/summary").json()["notifications"] == 0
    assert test_client.get("/api/inbox/unread-count").json()["unread_count"] == 0
