"""Weekly analytics are calendar weeks in the clinic's time zone, with machine dates.

Defect (coord/requests/backend-o4-analytics-week-starts-timezone.md):
- responses carried only English labels ("Sep 14"), no ISO date per bucket, so Russian
  and Uzbek screens showed English month names;
- buckets started Monday 00:00 UTC and naive values were read as UTC. The clinic runs
  on Asia/Tashkent (app/core/clinic_time.py: every clinic-facing day boundary is
  Tashkent), so a patient enrolled Monday 01:00 in Tashkent (Sunday 20:00 UTC) was
  counted in the previous week, while `users.created_at` — a `timestamp without time
  zone` column in the migrated schema, holding the session's Tashkent wall time — was
  bucketed on a different boundary than the tz-aware columns beside it.

Contract: buckets are Monday 00:00 Asia/Tashkent; `week_starts` are those Mondays as
ISO dates; `time_zone` names the zone; naive columns are read in the database session
TimeZone. The users table is switched to the migrated (naive) column type for the test.

Requires Postgres; skips on SQLite.
"""

from tests.session_cookies import access_token as _session_access_token
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="analytics week contract journey requires Postgres",
    ),
]

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.security import get_password_hash
from app.db.database import SessionLocal, engine
from app.main import app

PWD = "WeekContract123!"
SLUG = "week_contract"
SYSTEM_ADMIN, CLINIC_ADMIN = "+998955500001", "+998955500002"
TASHKENT = ZoneInfo("Asia/Tashkent")


def _monday_local():
    today = datetime.now(TASHKENT)
    monday = today - timedelta(days=today.weekday())
    return monday.replace(hour=0, minute=0, second=0, microsecond=0)


@pytest.fixture
def naive_users_created_at():
    """users.created_at as the migrations create it (alembic dacfb18d5e25: sa.DateTime())."""
    with engine.begin() as conn:
        original_type = conn.execute(text(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name='users' AND column_name='created_at'"
        )).scalar_one()
    if original_type == "timestamp without time zone":
        yield
        return
    assert original_type == "timestamp with time zone", original_type
    with engine.begin() as conn:
        conn.execute(
            text(
                "ALTER TABLE users ALTER COLUMN created_at TYPE timestamp without time zone "
                "USING created_at AT TIME ZONE current_setting('TimeZone')"
            )
        )
    yield
    with engine.begin() as conn:
        conn.execute(
            text(
                "ALTER TABLE users ALTER COLUMN created_at TYPE timestamp with time zone "
                "USING created_at AT TIME ZONE current_setting('TimeZone')"
            )
        )


@pytest.fixture
def world(naive_users_created_at):
    from app.models.clinic import Clinic
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.patient import Patient
    from app.models.user import User

    monday = _monday_local()
    db = SessionLocal()
    clinic = Clinic(slug=SLUG, name=SLUG)
    db.add(clinic)
    db.flush()

    def user(phone, role, created_at=None):
        row = User(role=role, is_active=True, hashed_password=get_password_hash(PWD))
        row.phone = phone
        row.full_name = f"O-INT {role}"
        if created_at is not None:
            row.created_at = created_at
        db.add(row)
        db.flush()
        return row

    user(SYSTEM_ADMIN, "admin")
    admin = user(CLINIC_ADMIN, "clinic_admin")
    db.add(DoctorClinicMembership(doctor_user_id=admin.id, clinic_id=clinic.id, status="active"))
    # Monday 01:00 Tashkent = Sunday 20:00 UTC: this week in the clinic.
    early_monday = user("+998955500003", "patient", created_at=monday + timedelta(hours=1))
    # Sunday 23:00 Tashkent: last week.
    user("+998955500004", "patient", created_at=monday - timedelta(hours=1))
    db.add(
        Patient(
            clinic_id=clinic.id,
            user_id=early_monday.id,
            enrollment_status="active",
            enrolled_at=monday + timedelta(hours=1),
        )
    )
    db.commit()
    total_users = db.query(User).count()
    db.close()
    return {"monday": monday, "total_users": total_users}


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


def _assert_week_axis(body, monday, n):
    assert body["time_zone"] == "Asia/Tashkent"
    assert len(body["week_starts"]) == len(body["weeks"]) == n
    expected = [(monday - timedelta(weeks=n - 1 - i)).date().isoformat() for i in range(n)]
    assert body["week_starts"] == expected


def test_platform_weeks_are_tashkent_calendar_weeks(world):
    client, headers = _session(SYSTEM_ADMIN)

    response = client.get("/api/admin/analytics/timeseries?weeks=4", headers=headers)

    assert response.status_code == 200, response.text[:300]
    body = response.json()
    assert body["new_users"][-2] == 1, body  # only the Sunday 23:00 Tashkent account
    assert body["new_users"][-1] == world["total_users"] - 1, body
    _assert_week_axis(body, world["monday"], 4)


def test_clinic_weeks_are_tashkent_calendar_weeks(world):
    client, headers = _session(CLINIC_ADMIN)

    response = client.get("/api/clinic/analytics/timeseries?weeks=4", headers=headers)

    assert response.status_code == 200, response.text[:300]
    body = response.json()
    # Enrolled Monday 01:00 Tashkent (Sunday 20:00 UTC): this week, not last.
    assert body["new_patients"] == [0, 0, 0, 1], body
    _assert_week_axis(body, world["monday"], 4)
