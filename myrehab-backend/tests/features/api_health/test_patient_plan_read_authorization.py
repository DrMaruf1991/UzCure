"""A patient plan read never names, or depends on, a plan the patient may not read.

Round 2 of FLOW-012, from the external GPT-6-astra review of `fe800a0d`. The
version-truth fields introduced there resolved "which plan is current" against
`is_current_version` alone, over the patient's WHOLE plan table. Three defects
follow from that, and all three are proven here through the real endpoints.

B1 — the replacement id leaked. `_current_version_plan_id` applied no lifecycle
or approval predicate, so a patient reading their delivered plan learned the id
of an approved-but-undelivered draft the same endpoint deliberately refuses to
show them. `/plans/my`, `/plans/my/current` and `/plans/{id}/schedule-status`
all leaked it.

B1b — and worse than a leak: because `can_start_now` was gated on that
resolution, an invisible draft made the patient's own delivered, ready plan
unstartable. A patient could be left holding a plan they were told to follow
and no way to begin it, on account of a document they cannot see.

B3 — a sole legacy plan with `is_current_version IS NULL` was labelled
non-current and unstartable, because `bool(None)` is false. The column is
`Column(Boolean, default=True)` — nullable, with a PYTHON-side default, so any
row not inserted through the ORM path can be NULL.

The decision written into the contract: a patient-facing read resolves version
truth over the PATIENT-VISIBLE, APPROVED projection — the same projection every
other field on these endpoints is already computed over. Among the plans the
patient has actually been given, the live one is the one flagged current, or,
when none is flagged, the most recent. A replacement is named only when the
patient may open it.

Requires Postgres; skips on SQLite.
"""

from tests.session_cookies import access_token as _session_access_token
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="patient plan read authorization journey requires Postgres",
    ),
]

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.core.security import get_password_hash
from app.db.database import SessionLocal
from app.main import app

PWD = "PlanAuthz123!"
SLUG = "plan_authz"
PATP = "+998954300003"


def _seed(plans: list[dict]) -> dict:
    """Create the clinic + patient and the given plan rows, in order."""
    from app.models.clinic import Clinic
    from app.models.patient import Patient
    from app.models.rehab_plan import RehabPlan
    from app.models.user import User

    db = SessionLocal()
    clinic = Clinic(slug=SLUG, name=SLUG)
    db.add(clinic)
    db.flush()
    patient_user = User(role="patient", is_active=True, hashed_password=get_password_hash(PWD))
    patient_user.phone = PATP
    patient_user.full_name = "Authz Patient"
    db.add(patient_user)
    db.flush()
    patient = Patient(user_id=patient_user.id, clinic_id=clinic.id, diagnosis="low back pain")
    db.add(patient)
    db.flush()

    ids = {"clinic_id": clinic.id, "patient_id": patient.id}
    for spec in plans:
        row = RehabPlan(
            patient_id=patient.id,
            clinic_id=clinic.id,
            diagnosis="low back pain",
            duration_weeks=8,
            readiness_check_completed=True,
            readiness_check_passed=True,
            **{k: v for k, v in spec.items() if k != "key"},
        )
        db.add(row)
        db.flush()
        ids[spec["key"]] = row.id
    db.commit()
    db.close()
    return ids


def _force_null_version(plan_id: int) -> None:
    """Write `is_current_version = NULL` the way a non-ORM writer would.

    The ORM cannot produce this: the column default is applied in Python at
    INSERT. Raw SQL is how the legacy rows this guards against came to exist,
    so raw SQL is how the test creates one.
    """
    from sqlalchemy import text

    db = SessionLocal()
    db.execute(
        text("UPDATE rehab_plans SET is_current_version = NULL WHERE id = :pid"),
        {"pid": plan_id},
    )
    db.commit()
    db.close()


def _login():
    client = TestClient(app)
    response = client.post(
        "/api/auth/login", json={"phone": PATP, "password": PWD}, headers={"X-Clinic-Slug": SLUG}
    )
    assert response.status_code == 200, response.text[:200]
    client.cookies.clear()
    return {"Authorization": f"Bearer {_session_access_token(response)}", "X-Clinic-Slug": SLUG}


DELIVERED = datetime(2026, 9, 1, 8, 0, tzinfo=timezone.utc)


def test_an_undelivered_draft_is_never_named_as_the_replacement(world_hidden_draft):
    """B1. The patient may not read the draft, so they may not learn its id."""
    ids = world_hidden_draft
    client = TestClient(app)
    headers = _login()

    detail = client.get(f"/api/plans/my/current?plan_id={ids['delivered']}", headers=headers)
    assert detail.status_code == 200, detail.text[:300]
    plan = detail.json()["plan"]
    assert plan["plan_id"] == ids["delivered"]
    assert plan["superseded_by_plan_id"] != ids["draft"], (
        "the id of an approved-but-undelivered draft leaked to the patient"
    )
    assert plan["superseded_by_plan_id"] is None, plan

    listing = client.get("/api/plans/my", headers=headers)
    assert listing.status_code == 200, listing.text[:300]
    rows = listing.json()
    assert ids["draft"] not in {r["plan_id"] for r in rows}, "the draft itself is not listed"
    for row in rows:
        assert row["superseded_by_plan_id"] != ids["draft"], f"draft id leaked in the list: {row}"

    schedule = client.get(f"/api/plans/{ids['delivered']}/schedule-status", headers=headers)
    assert schedule.status_code == 200, schedule.text[:300]
    assert schedule.json()["superseded_by_plan_id"] != ids["draft"], schedule.json()


def test_an_invisible_draft_does_not_make_the_patients_own_plan_unstartable(world_hidden_draft):
    """B1b. The patient holds one delivered, ready plan. They can start it."""
    ids = world_hidden_draft
    client = TestClient(app)
    headers = _login()

    schedule = client.get(f"/api/plans/{ids['delivered']}/schedule-status", headers=headers)
    assert schedule.status_code == 200, schedule.text[:300]
    body = schedule.json()
    assert body["can_start_now"] is True, (
        "a draft the patient cannot see made their own delivered, readiness-passed "
        f"plan unstartable: {body}"
    )
    assert body["is_current_version"] is True, body


def test_the_patients_own_draft_is_not_readable_through_schedule_status(world_hidden_draft):
    """B1c, pre-existing: the schedule read had ownership but no visibility gate,
    so it served the scheduling metadata of a plan no other read will show."""
    ids = world_hidden_draft
    client = TestClient(app)
    headers = _login()

    schedule = client.get(f"/api/plans/{ids['draft']}/schedule-status", headers=headers)
    assert schedule.status_code == 404, (
        f"an approved-but-undelivered draft answered a patient read: {schedule.text[:300]}"
    )


def test_a_sole_legacy_plan_with_no_version_flag_is_the_patients_current_plan():
    """B3. `bool(None)` is false; a legacy row must not be labelled replaced."""
    ids = _seed(
        [
            {
                "key": "only",
                "version_number": 1.0,
                "status": "delivered",
                "is_approved": True,
                "is_current_version": True,
                "delivered_at": DELIVERED,
            }
        ]
    )
    _force_null_version(ids["only"])

    client = TestClient(app)
    headers = _login()

    detail = client.get("/api/plans/my/current", headers=headers)
    assert detail.status_code == 200, detail.text[:300]
    plan = detail.json()["plan"]
    assert plan["plan_id"] == ids["only"]
    assert plan["is_current_version"] is True, (
        f"the patient's only plan was labelled a replaced version: {plan}"
    )
    assert plan["superseded_by_plan_id"] is None

    schedule = client.get(f"/api/plans/{ids['only']}/schedule-status", headers=headers)
    assert schedule.status_code == 200, schedule.text[:300]
    body = schedule.json()
    assert body["is_current_version"] is True, body
    assert body["can_start_now"] is True, (
        f"a legacy NULL version flag made a delivered, ready plan unstartable: {body}"
    )


def test_an_explicitly_superseded_plan_still_reports_its_visible_replacement():
    """The fix must not promote a row a clinician explicitly superseded: when the
    replacement IS visible, it is still named."""
    ids = _seed(
        [
            {
                "key": "old",
                "version_number": 1.0,
                "status": "delivered",
                "is_approved": True,
                "is_current_version": False,
                "delivered_at": DELIVERED,
            },
            {
                "key": "new",
                "version_number": 1.1,
                "status": "delivered",
                "is_approved": True,
                "is_current_version": True,
                "delivered_at": DELIVERED + timedelta(days=1),
            },
        ]
    )
    client = TestClient(app)
    headers = _login()

    detail = client.get(f"/api/plans/my/current?plan_id={ids['old']}", headers=headers)
    assert detail.status_code == 200, detail.text[:300]
    plan = detail.json()["plan"]
    assert plan["is_current_version"] is False
    assert plan["superseded_by_plan_id"] == ids["new"], plan

    schedule = client.get(f"/api/plans/{ids['old']}/schedule-status", headers=headers)
    assert schedule.json()["can_start_now"] is False, (
        "a plan with a visible replacement must never be offered as startable"
    )


def test_schedule_status_answers_for_a_plan_that_has_a_delivery_timestamp():
    """B4, pre-existing: `now` is aware and the code forced `delivered_at` naive,
    so every plan with a real delivery time raised TypeError -> 500. The earlier
    journey missed it because its fixtures left `delivered_at` NULL."""
    ids = _seed(
        [
            {
                "key": "only",
                "version_number": 1.0,
                "status": "delivered",
                "is_approved": True,
                "is_current_version": True,
                "delivered_at": DELIVERED,
            }
        ]
    )
    client = TestClient(app)
    headers = _login()

    schedule = client.get(f"/api/plans/{ids['only']}/schedule-status", headers=headers)
    assert schedule.status_code == 200, (
        f"schedule-status failed for a delivered plan: {schedule.text[:300]}"
    )
    body = schedule.json()
    assert body["days_since_delivery"] >= 0, body
    assert body["can_start_now"] is True, body


def test_the_schedule_flags_are_booleans_not_json_null():
    """B7. Four flags were newly declared `Optional[bool] = None` and a NULL
    column reached the client as JSON null; `ramp_up_days: int` fails validation
    outright when ramp-up is enabled with NULL days. These fields reached no
    client before this branch, so normalizing them now costs nothing."""
    from sqlalchemy import text

    ids = _seed(
        [
            {
                "key": "only",
                "version_number": 1.0,
                "status": "delivered",
                "is_approved": True,
                "is_current_version": True,
                "delivered_at": DELIVERED,
            }
        ]
    )
    db = SessionLocal()
    db.execute(
        text(
            "UPDATE rehab_plans SET readiness_check_completed = NULL, "
            "readiness_check_passed = NULL, patient_can_self_delay = NULL, "
            "ramp_up_enabled = TRUE, ramp_up_days = NULL WHERE id = :pid"
        ),
        {"pid": ids["only"]},
    )
    db.commit()
    db.close()

    client = TestClient(app)
    headers = _login()
    schedule = client.get(f"/api/plans/{ids['only']}/schedule-status", headers=headers)
    assert schedule.status_code == 200, (
        f"an enabled ramp-up with NULL days failed response validation: {schedule.text[:300]}"
    )
    body = schedule.json()
    # The readiness review was removed with the clearance section (owner
    # decision 2026-10-01): its flags are gone from the payload, not null.
    assert "readiness_check_completed" not in body and "readiness_check_passed" not in body, body
    for field in (
        "ramp_up_enabled",
        "patient_can_self_delay",
        "can_start_now",
        # `is_paused` is deliberately absent: it predates this branch and is
        # declared Optional on the live contract. Narrowing it would be a
        # contract change, not a fix.
    ):
        assert isinstance(body[field], bool), f"{field} serialized as {body[field]!r}, not a bool"
    assert body["ramp_up_days"] == 0, body


@pytest.fixture
def world_hidden_draft():
    """A delivered plan the patient holds, replaced by an approved draft that
    has NOT been delivered — the state the detail endpoint refuses to show."""
    return _seed(
        [
            {
                "key": "delivered",
                "version_number": 1.0,
                "status": "delivered",
                "is_approved": True,
                "is_current_version": False,
                "delivered_at": DELIVERED,
            },
            {
                "key": "draft",
                "version_number": 1.1,
                "status": "approved",
                "is_approved": True,
                "is_current_version": True,
            },
        ]
    )
