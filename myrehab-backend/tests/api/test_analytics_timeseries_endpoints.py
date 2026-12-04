"""Integration tests for the analytics time-series endpoints.

Exercises the REAL endpoint code (routing, auth dependency, DB query, bucketing,
response model) through FastAPI's TestClient against a seeded SQLite DB — not the
pure helper in isolation:

  - GET /api/admin/analytics/timeseries      (system admin, platform-wide)
  - GET /api/clinic/analytics/timeseries     (clinic admin, clinic-scoped)

Both bucket real timestamps (users.created_at / patients.enrolled_at /
plan_generation_jobs.created_at) into the last N ISO weeks and return parallel
arrays {weeks, ..., plans_generated}.
"""

from datetime import timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_user
from app.api.deps.tenant import get_current_clinic_id, resolve_clinic
from app.db.database import get_db
from app.main import app
from app.models.clinic import Clinic
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.patient import Patient
from app.models.plan_generation_job import PlanGenerationJob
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
    Patient.__table__,
    PlanGenerationJob.__table__,
    DoctorClinicMembership.__table__,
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
    state = {"user": None, "clinic_id": 1}

    def override_get_db():
        yield db_session

    def override_get_current_clinic_id():
        return int(state["clinic_id"] or 1)

    def override_get_current_user():
        if state["user"] is None:
            raise HTTPException(status_code=401, detail="Unauthorized")
        return state["user"]

    def override_resolve_clinic():
        # Return the clinic named by the current auth context; the membership
        # gate in require_clinic_admin re-checks access against a real row.
        return db_session.get(Clinic, int(state["clinic_id"] or 1))

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_clinic_id] = override_get_current_clinic_id
    app.dependency_overrides[get_current_user] = override_get_current_user
    app.dependency_overrides[resolve_clinic] = override_resolve_clinic

    with TestClient(app) as test_client:

        def auth_as(role: str, *, user_id: int = 1, clinic_id: int = 1):
            state["user"] = SimpleNamespace(id=user_id, role=role, is_active=True, full_name="Test")
            state["clinic_id"] = clinic_id

        yield test_client, auth_as

    app.dependency_overrides.clear()


# ---- helpers -------------------------------------------------------------

# Anchor "this week" fixtures to a point that is SAFELY inside the current ISO
# week, not to `now` minus a few hours.
#
# The endpoint buckets by ISO week. `now - timedelta(hours=3)` silently lands in
# the PREVIOUS week whenever the suite runs within 3 hours of Monday 00:00 UTC,
# so "2 users this week" became 1 and the test failed. Observed 2026-07-27
# (Monday, ISO week 31; the offset fell into week 30) — a flake that fires every
# Monday morning and looks like a product regression.
#
# Noon on the Monday of the current ISO week is >= 12 h from either boundary, so
# every in-week offset used below stays in the same bucket by construction.
#
# Changed 2026-09-17 (backend-o4-analytics-week-starts-timezone): weeks are calendar
# weeks in Asia/Tashkent, so the anchor is noon on the Tashkent Monday. A UTC Monday
# anchor falls in the previous clinic week when the suite runs Sunday 19:00-24:00 UTC.
#
# The anchor is a per-test fixture on the test's own instant (`now_utc`, read when the test runs). A
# module-level datetime.now() is read at collection: a suite that collects on Sunday evening and runs
# this file after Tashkent midnight compared last week's anchor with this week's buckets.
@pytest.fixture
def this_week(now_utc):
    local_now = now_utc.astimezone(ZoneInfo("Asia/Tashkent"))
    return (local_now - timedelta(days=local_now.weekday())).replace(
        hour=12, minute=0, second=0, microsecond=0
    )


def _mk_user(db, created_at):
    u = User(role="patient", is_active=True, created_at=created_at)
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def _mk_clinic(db, slug="test-clinic"):
    c = Clinic(
        name="Test", slug=slug, city="Tashkent", is_active=True, max_patients=500, max_doctors=50
    )
    db.add(c)
    db.commit()
    db.refresh(c)
    return c


def _mk_patient(db, clinic_id, enrolled_at, user_id):
    p = Patient(
        clinic_id=clinic_id, user_id=user_id, enrollment_status="active", enrolled_at=enrolled_at
    )
    db.add(p)
    db.commit()


def _mk_job(db, clinic_id, created_at, status="succeeded", job_id="j"):
    db.add(
        PlanGenerationJob(
            id=job_id,
            doctor_id=1,
            clinic_id=clinic_id,
            status=status,
            request_payload={},
            request_hash=f"h_{job_id}",
            created_at=created_at,
        )
    )
    db.commit()


def _mk_clinic_admin_membership(db, user_id, clinic_id):
    """Give `user_id` an active clinic-admin membership so require_clinic_admin's
    access gate passes for the resolved clinic (real row, not a super-admin bypass)."""
    db.add(
        DoctorClinicMembership(
            doctor_user_id=user_id,
            clinic_id=clinic_id,
            status="active",
        )
    )
    db.commit()


# =========================================================================
# GET /api/admin/analytics/timeseries
# =========================================================================


def test_admin_analytics_shape_and_length(client, db_session, this_week):
    test_client, auth_as = client
    auth_as("admin")
    res = test_client.get("/api/admin/analytics/timeseries?weeks=6")
    assert res.status_code == 200, res.text
    body = res.json()
    assert len(body["weeks"]) == 6
    assert len(body["new_users"]) == 6
    assert len(body["plans_generated"]) == 6
    assert "generated_at" in body
    assert body["time_zone"] == "Asia/Tashkent"
    assert body["week_starts"][-1] == this_week.date().isoformat()
    assert len(body["week_starts"]) == 6


def test_admin_analytics_counts_users_and_plans_this_week(client, db_session, this_week):
    test_client, auth_as = client
    clinic = _mk_clinic(db_session)
    # 2 users this week, 1 last week
    _mk_user(db_session, this_week)
    _mk_user(db_session, this_week - timedelta(hours=3))
    _mk_user(db_session, this_week - timedelta(days=8))
    # 3 succeeded plans this week, 1 failed (excluded), 1 six months ago (out of window)
    _mk_job(db_session, clinic.id, this_week, job_id="a")
    _mk_job(db_session, clinic.id, this_week - timedelta(hours=1), job_id="b")
    _mk_job(db_session, clinic.id, this_week - timedelta(hours=2), job_id="c")
    _mk_job(db_session, clinic.id, this_week, status="failed", job_id="d")
    _mk_job(db_session, clinic.id, this_week - timedelta(weeks=30), job_id="e")

    auth_as("admin")
    body = test_client.get("/api/admin/analytics/timeseries?weeks=8").json()
    assert body["new_users"][-1] == 2  # current week
    assert sum(body["new_users"]) == 3  # the 3rd user is within the 8-week window
    assert body["plans_generated"][-1] == 3  # failed excluded, out-of-window excluded
    assert sum(body["plans_generated"]) == 3


def test_admin_analytics_weeks_param_is_clamped(client, db_session):
    test_client, auth_as = client
    auth_as("admin")
    assert len(test_client.get("/api/admin/analytics/timeseries?weeks=1").json()["weeks"]) == 4
    assert len(test_client.get("/api/admin/analytics/timeseries?weeks=999").json()["weeks"]) == 26


def test_admin_analytics_requires_admin_role(client, db_session):
    test_client, auth_as = client
    auth_as("doctor")
    res = test_client.get("/api/admin/analytics/timeseries")
    assert res.status_code == 403


# =========================================================================
# GET /api/clinic/analytics/timeseries
# =========================================================================


def test_clinic_analytics_is_clinic_scoped(client, db_session, this_week):
    test_client, auth_as = client
    mine = _mk_clinic(db_session, slug="mine")
    other = _mk_clinic(db_session, slug="other")
    u1 = _mk_user(db_session, this_week)
    u2 = _mk_user(db_session, this_week)
    # 1 patient + 2 plans in MY clinic this week; noise in the OTHER clinic
    _mk_patient(db_session, mine.id, this_week, user_id=u1.id)
    _mk_patient(db_session, other.id, this_week, user_id=u2.id)
    _mk_job(db_session, mine.id, this_week, job_id="m1")
    _mk_job(db_session, mine.id, this_week - timedelta(hours=1), job_id="m2")
    _mk_job(db_session, other.id, this_week, job_id="o1")
    _mk_clinic_admin_membership(db_session, user_id=1, clinic_id=mine.id)

    auth_as("clinic_admin", user_id=1, clinic_id=mine.id)
    body = test_client.get("/api/clinic/analytics/timeseries?weeks=8").json()
    assert body["new_patients"][-1] == 1
    assert sum(body["new_patients"]) == 1  # other clinic excluded
    assert body["plans_generated"][-1] == 2
    assert sum(body["plans_generated"]) == 2  # other clinic excluded


def test_clinic_analytics_requires_clinic_admin_role(client, db_session):
    test_client, auth_as = client
    auth_as("patient")
    res = test_client.get("/api/clinic/analytics/timeseries")
    assert res.status_code == 403


def test_clinic_analytics_empty_clinic_returns_zeroed_series(client, db_session, this_week):
    test_client, auth_as = client
    clinic = _mk_clinic(db_session)
    _mk_clinic_admin_membership(db_session, user_id=1, clinic_id=clinic.id)
    auth_as("clinic_admin", user_id=1, clinic_id=clinic.id)
    body = test_client.get("/api/clinic/analytics/timeseries?weeks=5").json()
    assert body["new_patients"] == [0, 0, 0, 0, 0]
    assert body["plans_generated"] == [0, 0, 0, 0, 0]
    assert body["time_zone"] == "Asia/Tashkent"
    assert body["week_starts"][-1] == this_week.date().isoformat()
