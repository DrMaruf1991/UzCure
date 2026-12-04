"""The feed's own severity census — /api/inbox/ `severity_totals`.

THE DEFECT THIS CLOSES. Until this contract existed, the only severity
breakdown the API emitted was ``by_severity`` on /api/inbox/unread-count,
which counts UNREAD items. The doctor's inbox screen used it to label the
control that FILTERS the feed — and the feed is ``status_filter=all``, ordered
severity-first. Measured against the live local API on 2026-09-18:

    GET /api/inbox/unread-count
      {"unread_count":8,"unresolved_alert_count":0,"by_severity":{"normal":8}}
    GET /api/inbox/?status_filter=all&lang=en&page=1&limit=24
      total=24, and the FIRST SIXTEEN rows are severity "high"

so the screen's severity strip offered exactly one chip, "Routine · 8 unread",
above sixteen cards badged "High" that it could neither name nor select; and
an earlier state of the same inbox produced a chip reading "High · 10 unread"
that selected 16 rows.

Neither endpoint lied. The census the screen needed did not exist, so the
screen substituted a different population's census for it. These tests pin the
property that makes the substitution unnecessary and detectable:

    for every entry in `severity_totals`, `total` is EXACTLY the number of rows
    the same request returns when `severity` is set to that entry.

`test_severity_totals_equal_what_the_severity_filter_returns` is the barrier.
Delete the census, or count it after the severity filter, or count unread rows
into `total`, and it fails.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Dict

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
from app.services import alert_compat as ac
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
    state: Dict[str, object] = {"user": None, "clinic_id": 1}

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

        def auth_as(user: User, *, clinic_id: int) -> None:
            state["user"] = SimpleNamespace(
                id=user.id,
                role=user.role,
                is_active=True,
                full_name=getattr(user, "full_name", None),
                current_clinic=SimpleNamespace(id=clinic_id),
            )
            state["clinic_id"] = clinic_id

        yield test_client, auth_as

    app.dependency_overrides.clear()


def _seed(db_session) -> dict:
    clinic = Clinic(name="A", slug="a", city="Tashkent", is_active=True)
    db_session.add(clinic)
    db_session.commit()
    db_session.refresh(clinic)

    patient_user = User(role="patient", is_active=True)
    doctor_user = User(role="doctor", is_active=True)
    db_session.add_all([patient_user, doctor_user])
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
    return {"clinic": clinic, "patient": patient, "doctor_user": doctor_user}


def _make_notif(db_session, user_id: int, *, priority: str, read: bool) -> Notification:
    now = datetime.now(timezone.utc)
    n = Notification(
        user_id=user_id,
        title="T",
        body="B",
        notification_type="task_reminder",
        priority=priority,
        status="read" if read else "pending",
        read_at=now if read else None,
    )
    db_session.add(n)
    db_session.commit()
    return n


def _totals(payload) -> dict:
    return {row["severity"]: row["total"] for row in payload["severity_totals"]}


def _unread(payload) -> dict:
    return {row["severity"]: row["unread"] for row in payload["severity_totals"]}


# ---------------------------------------------------------------------------


def test_severity_totals_count_the_feed_not_the_unread_subset(client, db_session):
    """The exact live shape: every "high" row read, every "normal" row unread.

    Before this contract the screen's only severity index was
    ``by_severity`` = {"normal": 3} — which cannot name, count or select the
    four "high" rows the feed puts FIRST.
    """
    test_client, auth_as = client
    ctx = _seed(db_session)
    doctor_id = ctx["doctor_user"].id
    for _ in range(4):
        _make_notif(db_session, doctor_id, priority="high", read=True)
    for _ in range(3):
        _make_notif(db_session, doctor_id, priority="normal", read=False)

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic"].id)
    feed = test_client.get("/api/inbox/", params={"status_filter": "all"}).json()

    assert feed["total"] == 7
    assert _totals(feed) == {"high": 4, "normal": 3}
    assert _unread(feed) == {"high": 0, "normal": 3}

    # The unread census, which the screen used to label this filter, agrees
    # with `unread` and NOT with `total` — that difference is the defect.
    unread_count = test_client.get("/api/inbox/unread-count").json()
    assert unread_count["by_severity"] == {"normal": 3}


def test_severity_totals_equal_what_the_severity_filter_returns(client, db_session):
    """THE BARRIER. A count offered by a filter is the count that filter selects."""
    test_client, auth_as = client
    ctx = _seed(db_session)
    doctor_id = ctx["doctor_user"].id
    for _ in range(2):
        ac.create_alert(
            db_session,
            patient_id=ctx["patient"].id,
            type="pain",
            message="Pain spike",
            severity="critical",
        )
    db_session.commit()
    for _ in range(5):
        _make_notif(db_session, doctor_id, priority="high", read=True)
    _make_notif(db_session, doctor_id, priority="high", read=False)
    for _ in range(3):
        _make_notif(db_session, doctor_id, priority="normal", read=False)

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic"].id)
    feed = test_client.get("/api/inbox/", params={"status_filter": "all", "limit": 100}).json()

    assert feed["severity_totals"], "the feed states its own severity census"
    for row in feed["severity_totals"]:
        narrowed = test_client.get(
            "/api/inbox/",
            params={"status_filter": "all", "limit": 100, "severity": row["severity"]},
        ).json()
        assert narrowed["total"] == row["total"], (
            f"severity_totals says {row['severity']}={row['total']}, "
            f"but filtering to it returns {narrowed['total']} rows"
        )
        assert len(narrowed["items"]) == row["total"]
        assert {i["severity"] for i in narrowed["items"]} <= {row["severity"]}
        assert sum(1 for i in narrowed["items"] if not i["is_read"]) == row["unread"]


def test_severity_totals_are_clinically_ordered(client, db_session):
    """Critical is never a chip in the middle of a strip ordered by GROUP BY."""
    test_client, auth_as = client
    ctx = _seed(db_session)
    doctor_id = ctx["doctor_user"].id
    _make_notif(db_session, doctor_id, priority="normal", read=False)
    _make_notif(db_session, doctor_id, priority="low", read=False)
    _make_notif(db_session, doctor_id, priority="high", read=False)
    ac.create_alert(
        db_session,
        patient_id=ctx["patient"].id,
        type="pain",
        message="Pain spike",
        severity="critical",
    )
    db_session.commit()

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic"].id)
    feed = test_client.get("/api/inbox/", params={"status_filter": "all"}).json()
    order = [row["severity"] for row in feed["severity_totals"]]
    assert order == ["critical", "high", "normal", "low"]
    # And the rows themselves are in the same order, so the strip and the list
    # read top-to-bottom the same way.
    assert [i["severity"] for i in feed["items"]] == ["critical", "high", "normal", "low"]


def test_severity_totals_survive_a_severity_selection(client, db_session):
    """Selecting one severity must not erase the chips that offer the others."""
    test_client, auth_as = client
    ctx = _seed(db_session)
    doctor_id = ctx["doctor_user"].id
    for _ in range(2):
        _make_notif(db_session, doctor_id, priority="high", read=False)
    for _ in range(4):
        _make_notif(db_session, doctor_id, priority="normal", read=True)

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic"].id)
    narrowed = test_client.get(
        "/api/inbox/", params={"status_filter": "all", "severity": "high"}
    ).json()
    assert _totals(narrowed) == {"high": 2, "normal": 4}
    assert narrowed["total"] == 2


def test_severity_totals_follow_the_status_filter(client, db_session):
    """The census describes the population the caller is actually looking at."""
    test_client, auth_as = client
    ctx = _seed(db_session)
    doctor_id = ctx["doctor_user"].id
    _make_notif(db_session, doctor_id, priority="high", read=True)
    _make_notif(db_session, doctor_id, priority="high", read=False)
    _make_notif(db_session, doctor_id, priority="normal", read=False)

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic"].id)
    assert _totals(
        test_client.get("/api/inbox/", params={"status_filter": "all"}).json()
    ) == {"high": 2, "normal": 1}
    assert _totals(
        test_client.get("/api/inbox/", params={"status_filter": "unread"}).json()
    ) == {"high": 1, "normal": 1}
    assert _totals(
        test_client.get("/api/inbox/", params={"status_filter": "read"}).json()
    ) == {"high": 1}


def test_empty_inbox_states_an_empty_census_not_a_missing_one(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)
    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic"].id)
    feed = test_client.get("/api/inbox/", params={"status_filter": "all"}).json()
    assert feed["total"] == 0
    assert feed["severity_totals"] == []
