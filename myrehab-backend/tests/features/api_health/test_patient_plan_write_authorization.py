"""A patient can only act on a plan they may read, and never on a replaced one.

Round 3 of FLOW-012. Round 2 gave the patient-facing READS one authorization
projection (`patient_readable_plans`) and made them say which version they were
serving. The WRITES were left on the old gate — ownership alone — which turned
an inconsistency into its worse half: a patient could act on a plan the API
refuses to show them, and could schedule, delay, pause or resume a version their
clinician had already replaced.

Five endpoints, all `require_patient()` (a sixth, `readiness-check`, was
removed with the readiness review on 2026-10-01):

    POST /plans/{id}/set-start-date
    POST /plans/{id}/delay
    POST /plans/{id}/pause
    POST /plans/{id}/resume
    POST /plans/{id}/delivery/acknowledge   (+ /delivery/opened)

Two different wrongs, deliberately given two different answers:

**A plan the patient may not read → 404.** Identical to the reads. A refusal
that disclosed the plan's status would tell them something about a document the
API will not show them; the old code did exactly that, answering
`400 Cannot set start date in status 'approved'` for a doctor's draft.

**A readable plan that was superseded → 409 `PLAN_SUPERSEDED`, naming
`current_plan_id`.** Not 404: the patient CAN read this plan — the read serves
it as history — so calling it "not found" would be a lie, and would strand
someone who tapped "start" on yesterday's instructions with nowhere to go. The
read says what replaced it; the write refuses and says the same thing.

**Except the delivery confirmations, which stay allowed on a superseded plan.**
Acknowledging that you read a document you really received is a historical fact
about a delivery that really happened. Refusing it would leave the record
permanently saying "never acknowledged" for a plan the patient actually read,
and the write touches `PlanDeliveryConfirmation` only — it changes no plan
state, schedules nothing and starts nothing. They still 404 outside the
readable projection.

Requires Postgres; skips on SQLite.
"""

from tests.session_cookies import access_token as _session_access_token
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="patient plan write authorization journey requires Postgres",
    ),
]

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.security import get_password_hash
from app.db.database import SessionLocal
from app.main import app

PWD = "PlanWrite123!"
SLUG = "plan_write_authz"
PATP = "+998954500003"

DELIVERED_AT = datetime(2026, 9, 1, 8, 0, tzinfo=timezone.utc)
# Inside the doctor's allowed window: delivered_at + [earliest_start_days,
# latest_start_days] = 2026-09-01 .. 2026-09-15.
PLANNED_START = datetime(2026, 9, 10, 8, 0, tzinfo=timezone.utc)


def _seed(plans: list[dict]) -> dict:
    from app.models.clinic import Clinic
    from app.models.patient import Patient
    from app.models.rehab_plan import RehabPlan
    from app.models.user import User

    db = SessionLocal()
    clinic = Clinic(slug=SLUG, name=SLUG)
    db.add(clinic)
    db.flush()
    user = User(role="patient", is_active=True, hashed_password=get_password_hash(PWD))
    user.phone = PATP
    user.full_name = "Write Authz Patient"
    db.add(user)
    db.flush()
    patient = Patient(user_id=user.id, clinic_id=clinic.id, diagnosis="low back pain")
    db.add(patient)
    db.flush()

    ids = {"clinic_id": clinic.id, "patient_id": patient.id}
    for spec in plans:
        row = RehabPlan(
            patient_id=patient.id,
            clinic_id=clinic.id,
            diagnosis="low back pain",
            duration_weeks=8,
            **{k: v for k, v in spec.items() if k != "key"},
        )
        db.add(row)
        db.flush()
        ids[spec["key"]] = row.id
    db.commit()
    db.close()
    return ids


def _login():
    client = TestClient(app)
    response = client.post(
        "/api/auth/login", json={"phone": PATP, "password": PWD}, headers={"X-Clinic-Slug": SLUG}
    )
    assert response.status_code == 200, response.text[:200]
    client.cookies.clear()
    return {"Authorization": f"Bearer {_session_access_token(response)}", "X-Clinic-Slug": SLUG}


def _acknowledge(client, headers, plan_id: int):
    """`set-start-date` refuses until the delivery is acknowledged, so every
    scheduling case has to get past that guard before it can reach the
    version guard this journey is about."""
    return client.post(
        f"/api/plans/{plan_id}/delivery/acknowledge",
        headers=headers,
        json={"read_duration_seconds": 30},
    )


def _plan_column(plan_id: int, column: str):
    db = SessionLocal()
    try:
        return db.execute(
            text(f"SELECT {column} FROM rehab_plans WHERE id = :pid"), {"pid": plan_id}
        ).scalar()
    finally:
        db.close()


# Every patient write, as (label, method, path suffix, body). `delivery/*` is
# listed separately because it is the one family that stays allowed on history.
def _scheduling_writes(plan_id: int):
    return [
        (
            "set-start-date",
            f"/api/plans/{plan_id}/set-start-date",
            {"start_date": PLANNED_START.date().isoformat()},
        ),
        ("delay", f"/api/plans/{plan_id}/delay", {"reason": "work", "notes": "busy"}),
        ("pause", f"/api/plans/{plan_id}/pause", {"reason": "pain_flare"}),
        ("resume", f"/api/plans/{plan_id}/resume", {}),
    ]


def _delivery_writes(plan_id: int):
    return [
        ("delivery/opened", f"/api/plans/{plan_id}/delivery/opened", {}),
        (
            "delivery/acknowledge",
            f"/api/plans/{plan_id}/delivery/acknowledge",
            {"read_duration_seconds": 30},
        ),
    ]


@pytest.fixture
def superseded_world():
    """A delivered plan the clinician replaced, and the live plan that replaced it."""
    return _seed(
        [
            {
                "key": "old",
                "version_number": 1.0,
                "status": "delivered",
                "is_approved": True,
                "is_current_version": False,
                "delivered_at": DELIVERED_AT,
                "planned_start_date": PLANNED_START,
                "readiness_check_completed": True,
                "readiness_check_passed": True,
            },
            {
                "key": "current",
                "version_number": 1.1,
                "status": "delivered",
                "is_approved": True,
                "is_current_version": True,
                "delivered_at": DELIVERED_AT + timedelta(days=1),
                "readiness_check_completed": True,
                "readiness_check_passed": True,
            },
        ]
    )


@pytest.fixture
def hidden_draft_world():
    """A delivered plan, and an approved-but-undelivered draft the reads refuse."""
    return _seed(
        [
            {
                "key": "delivered",
                "version_number": 1.0,
                "status": "delivered",
                "is_approved": True,
                "is_current_version": False,
                "delivered_at": DELIVERED_AT,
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


def test_scheduling_a_superseded_plan_is_refused_and_names_the_current_one(superseded_world):
    ids = superseded_world
    client = TestClient(app)
    headers = _login()

    assert _acknowledge(client, headers, ids["old"]).status_code == 200

    for label, path, body in _scheduling_writes(ids["old"]):
        response = client.post(path, headers=headers, json=body)
        assert response.status_code == 409, (
            f"{label} acted on a plan the clinician had already replaced: "
            f"{response.status_code} {response.text[:200]}"
        )
        error = response.json()["error"]
        assert error["code"] == "PLAN_SUPERSEDED", error
        assert error["details"] and error["details"][0]["current_plan_id"] == ids["current"], (
            f"{label} refused without telling the patient what replaced the plan: {error}"
        )


def test_a_superseded_plan_is_left_exactly_as_it_was(superseded_world):
    """The refusal must be a refusal — not a write that also reports an error."""
    ids = superseded_world
    client = TestClient(app)
    headers = _login()

    _acknowledge(client, headers, ids["old"])
    before = {
        column: _plan_column(ids["old"], column)
        for column in ("status", "planned_start_date", "delay_reason", "delay_count", "is_paused")
    }
    for _label, path, body in _scheduling_writes(ids["old"]):
        client.post(path, headers=headers, json=body)
    after = {column: _plan_column(ids["old"], column) for column in before}
    assert after == before, f"a refused write still changed the replaced plan: {before} -> {after}"


def test_the_current_plan_still_accepts_the_same_writes(superseded_world):
    """The gate must bound the writes, not block them."""
    ids = superseded_world
    client = TestClient(app)
    headers = _login()

    assert _acknowledge(client, headers, ids["current"]).status_code == 200
    # Delay first: since 2026-10-01 a start date that has come activates the
    # plan at once, and only a delivered plan can be delayed.
    response = client.post(
        f"/api/plans/{ids['current']}/delay",
        headers=headers,
        json={"reason": "work", "notes": "busy"},
    )
    assert response.status_code == 200, response.text[:300]

    response = client.post(
        f"/api/plans/{ids['current']}/set-start-date",
        headers=headers,
        json={"start_date": PLANNED_START.date().isoformat()},
    )
    assert response.status_code == 200, (
        f"the live plan was refused its own start date: {response.text[:300]}"
    )
    assert _plan_column(ids["current"], "planned_start_date") is not None


def test_a_delivery_that_really_happened_can_still_be_acknowledged(superseded_world):
    """Acknowledging a document you actually received is a historical fact. The
    write touches PlanDeliveryConfirmation only — no plan state, no schedule."""
    ids = superseded_world
    client = TestClient(app)
    headers = _login()

    status_before = _plan_column(ids["old"], "status")
    for label, path, body in _delivery_writes(ids["old"]):
        response = client.post(path, headers=headers, json=body)
        assert response.status_code == 200, (
            f"{label} refused a delivery the patient really received: "
            f"{response.status_code} {response.text[:200]}"
        )
    assert _plan_column(ids["old"], "status") == status_before

    from app.models.plan_delivery_confirmation import PlanDeliveryConfirmation

    db = SessionLocal()
    conf = (
        db.query(PlanDeliveryConfirmation)
        .filter(PlanDeliveryConfirmation.plan_id == ids["old"])
        .one()
    )
    assert conf.opened_at is not None and conf.acknowledged_at is not None
    db.close()


def test_no_patient_write_touches_a_plan_the_patient_may_not_read(hidden_draft_world):
    """404, and nothing about the draft's status in the body — the old code
    answered `400 Cannot set start date in status 'approved'`."""
    ids = hidden_draft_world
    client = TestClient(app)
    headers = _login()

    for label, path, body in _scheduling_writes(ids["draft"]) + _delivery_writes(ids["draft"]):
        response = client.post(path, headers=headers, json=body)
        assert response.status_code == 404, (
            f"{label} answered for a plan the patient may not read: "
            f"{response.status_code} {response.text[:200]}"
        )
        assert "approved" not in response.text.lower(), (
            f"{label} disclosed the hidden draft's status: {response.text[:200]}"
        )


def test_an_unapproved_plan_cannot_be_scheduled_even_when_its_status_says_delivered():
    """The reads require `is_approved`; the writes never did. A row carrying
    `status='delivered'` with `is_approved=false` — reachable only outside the
    ORM path, which is how the NULL version flags in B3 arose — could be
    scheduled by a patient although no read would serve it."""
    ids = _seed(
        [
            {
                "key": "only",
                "version_number": 1.0,
                "status": "delivered",
                "is_approved": True,
                "is_current_version": True,
                "delivered_at": DELIVERED_AT,
            }
        ]
    )
    db = SessionLocal()
    db.execute(
        text("UPDATE rehab_plans SET is_approved = false WHERE id = :pid"), {"pid": ids["only"]}
    )
    db.commit()
    db.close()

    client = TestClient(app)
    headers = _login()
    # Acknowledging is itself a patient write on this plan, and it must be
    # refused for the same reason. Before the fix it succeeded, which is what
    # let the scheduling call below reach a plan no read will serve.
    assert _acknowledge(client, headers, ids["only"]).status_code == 404
    response = client.post(
        f"/api/plans/{ids['only']}/set-start-date",
        headers=headers,
        json={"start_date": PLANNED_START.date().isoformat()},
    )
    assert response.status_code == 404, (
        f"a patient scheduled a plan no read will serve: {response.status_code} "
        f"{response.text[:200]}"
    )
    assert _plan_column(ids["only"], "planned_start_date") is None


def test_pause_and_resume_refuse_a_superseded_plan_in_their_own_states():
    """`pause` needs ACTIVE and `resume` needs PAUSED, so the superseded rows
    above never reached their own guards. These do."""
    ids = _seed(
        [
            {
                "key": "old_active",
                "version_number": 1.0,
                "status": "active",
                "is_approved": True,
                "is_current_version": False,
                "delivered_at": DELIVERED_AT,
            },
            {
                "key": "current",
                "version_number": 1.1,
                "status": "delivered",
                "is_approved": True,
                "is_current_version": True,
                "delivered_at": DELIVERED_AT + timedelta(days=1),
            },
        ]
    )
    client = TestClient(app)
    headers = _login()

    response = client.post(
        f"/api/plans/{ids['old_active']}/pause", headers=headers, json={"reason": "pain_flare"}
    )
    assert response.status_code == 409, (
        f"a replaced active plan was paused: {response.status_code} {response.text[:200]}"
    )
    assert response.json()["error"]["code"] == "PLAN_SUPERSEDED"
    assert _plan_column(ids["old_active"], "status") == "active"

    db = SessionLocal()
    db.execute(
        text("UPDATE rehab_plans SET status = 'paused', paused_at = now() WHERE id = :pid"),
        {"pid": ids["old_active"]},
    )
    db.commit()
    db.close()

    response = client.post(f"/api/plans/{ids['old_active']}/resume", headers=headers, json={})
    assert response.status_code == 409, (
        f"a replaced paused plan was resumed: {response.status_code} {response.text[:200]}"
    )
    assert _plan_column(ids["old_active"], "status") == "paused"
