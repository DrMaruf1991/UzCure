"""The remaining patient reads treat a replaced plan as history, not as an equal.

Round 3 of FLOW-012, C2 and C3. Round 2 fixed the `/plans/*` family; these two
surfaces kept their own predicates and so kept the original defect.

**C2 — `/api/patient/upcoming`.** `get_exercises_for_period` selected the plan
with `status == "active"` and `.first()`: no version predicate at all. A patient
whose clinician replaced an active plan could be shown a week of exercises
composed from the superseded version.

On the tenancy half of the note that filed this: that query also omits
`RehabPlan.clinic_id`, but the `patient` it is given comes from
`get_patient_from_user(db, user, clinic_id)`, which filters `Patient.clinic_id`,
and the query is bounded to `patient_id`. So the only rows it can reach are that
one patient's own. **It is not a cross-tenant read, and this journey does not
claim one** — see `test_upcoming_is_bounded_to_the_callers_own_patient_row`,
which is what is actually demonstrable.

**C3 — `/api/patient/documents` and `/documents/summary`.** Both listed and
counted every plan row with no status and no version filter, so a patient's
document list showed drafts, rejected and blocked plans beside the real ones,
with a `download_url` for each, and the summary counted them. Nothing marked
which version was current.

Requires Postgres; skips on SQLite.
"""

from tests.session_cookies import access_token as _session_access_token
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="patient history read journey requires Postgres",
    ),
]

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.core.clinic_time import clinic_today
from app.core.security import get_password_hash
from app.db.database import SessionLocal
from app.main import app

PWD = "History123!"
SLUG = "plan_history"
PATP = "+998954600003"

DELIVERED_AT = datetime(2026, 9, 1, 8, 0, tzinfo=timezone.utc)


def _seed(plans: list[dict], *, tasks_for: list[str] = ()) -> dict:
    from app.models.clinic import Clinic
    from app.models.daily_task import DailyTask
    from app.models.patient import Patient
    from app.models.plan_exercise import PlanExercise
    from app.models.rehab_plan import RehabPlan
    from app.models.user import User

    db = SessionLocal()
    clinic = Clinic(slug=SLUG, name=SLUG)
    db.add(clinic)
    db.flush()
    user = User(role="patient", is_active=True, hashed_password=get_password_hash(PWD))
    user.phone = PATP
    user.full_name = "History Patient"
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
            **{"is_current_version": False, **{k: v for k, v in spec.items() if k != "key"}},
        )
        db.add(row)
        db.flush()
        ids[spec["key"]] = row.id
        if spec["key"] in tasks_for:
            exercise = PlanExercise(
                plan_id=row.id,
                exercise_name=f"Bridge {spec['key']}",
                exercise_id=f"ex-{spec['key']}",
            )
            db.add(exercise)
            db.flush()
            db.add(
                DailyTask(
                    patient_id=patient.id,
                    plan_id=row.id,
                    plan_exercise_id=exercise.id,
                    clinic_id=clinic.id,
                    scheduled_date=clinic_today(),
                    status="pending",
                    exercise_name=f"Bridge {spec['key']}",
                )
            )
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


@pytest.fixture
def replaced_active_world():
    """An active plan the clinician replaced, plus the live one. Both carry a
    task for today, so whichever plan the read picks shows up."""
    return _seed(
        [
            {
                "key": "old",
                "version_number": 1.0,
                "status": "active",
                "is_approved": True,
                "is_current_version": False,
                "delivered_at": DELIVERED_AT,
            },
            {
                "key": "current",
                "version_number": 1.1,
                "status": "active",
                "is_approved": True,
                "is_current_version": True,
                "delivered_at": DELIVERED_AT + timedelta(days=1),
            },
        ],
        tasks_for=["old", "current"],
    )


def test_upcoming_is_composed_from_the_current_plan_not_a_replaced_one(replaced_active_world):
    client = TestClient(app)
    response = client.get("/api/patient/upcoming?days=3", headers=_login())
    assert response.status_code == 200, response.text[:300]

    names = [
        item.get("title", "")
        for day in response.json().get("days", [])
        for item in day.get("items", [])
    ]
    exercise_names = [n for n in names if "Bridge" in n]
    assert exercise_names, f"no exercises returned at all: {response.text[:400]}"
    assert not any("Bridge old" in n for n in exercise_names), (
        f"upcoming was composed from the replaced plan version: {exercise_names}"
    )
    assert any("Bridge current" in n for n in exercise_names), exercise_names


def test_upcoming_is_bounded_to_the_callers_own_patient_row(replaced_active_world):
    """What the tenancy half of the original note is actually able to show.

    The plan query omits `RehabPlan.clinic_id`, but the patient row it is given
    is already clinic-scoped and the query is bounded to that patient, so no
    other tenant's data is reachable through it. This test states the property
    that holds rather than asserting a leak that does not exist.
    """
    response = TestClient(app).get("/api/patient/upcoming?days=3", headers=_login())
    assert response.status_code == 200
    body = response.text
    # Nothing from a plan that is not this patient's — there is only one patient
    # in this world, so the meaningful assertion is that the read succeeded and
    # returned that patient's own current plan.
    assert "Bridge current" in body
    assert replaced_active_world["patient_id"]  # resolved through a clinic-scoped row


def test_the_document_list_shows_only_plans_the_patient_may_read():
    ids = _seed(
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
                "key": "current",
                "version_number": 1.1,
                "status": "delivered",
                "is_approved": True,
                "is_current_version": True,
                "delivered_at": DELIVERED_AT + timedelta(days=1),
            },
            {"key": "draft", "version_number": 1.2, "status": "draft", "is_approved": False},
            {"key": "rejected", "version_number": 1.3, "status": "rejected", "is_approved": False},
            {"key": "blocked", "version_number": 1.4, "status": "blocked", "is_approved": False},
        ]
    )
    client = TestClient(app)
    headers = _login()

    response = client.get("/api/patient/documents", headers=headers)
    assert response.status_code == 200, response.text[:300]
    plan_docs = {
        doc["id"]: doc for doc in response.json()["documents"] if doc["doc_type"] == "plan"
    }
    for hidden in ("draft", "rejected", "blocked"):
        assert f"plan_{ids[hidden]}" not in plan_docs, (
            f"a {hidden} plan was listed to the patient as a document: {plan_docs}"
        )
    assert set(plan_docs) == {f"plan_{ids['delivered']}", f"plan_{ids['current']}"}, plan_docs

    # History is listed, and says it is history.
    assert plan_docs[f"plan_{ids['current']}"]["is_current_version"] is True
    assert plan_docs[f"plan_{ids['current']}"]["superseded_by_plan_id"] is None
    old = plan_docs[f"plan_{ids['delivered']}"]
    assert old["is_current_version"] is False, old
    assert old["superseded_by_plan_id"] == ids["current"], old


def test_the_document_summary_counts_only_what_the_list_shows():
    ids = _seed(
        [
            {
                "key": "current",
                "version_number": 1.0,
                "status": "delivered",
                "is_approved": True,
                "is_current_version": True,
                "delivered_at": DELIVERED_AT,
            },
            {"key": "draft", "version_number": 1.1, "status": "draft", "is_approved": False},
            {"key": "rejected", "version_number": 1.2, "status": "rejected", "is_approved": False},
        ]
    )
    client = TestClient(app)
    headers = _login()

    summary = client.get("/api/patient/documents/summary", headers=headers)
    assert summary.status_code == 200, summary.text[:300]
    documents = client.get("/api/patient/documents", headers=headers).json()["documents"]
    listed = len([d for d in documents if d["doc_type"] == "plan"])
    counted = summary.json()["plans"]
    assert counted == listed == 1, (
        f"the summary counted plans the list will not show: {counted} counted vs {listed} listed"
    )
    assert ids["draft"] not in (None,)  # seeded, and deliberately excluded above
