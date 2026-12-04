"""A report the screen says went "to support" has to reach somebody.

`POST /api/patient/safety-reports` routes by kind. A `safety` report becomes an
AdverseEvent with status `reported` — the pharmacovigilance queue a clinician
already works, which is a real destination. A `technical` report becomes a
SupportConversation, and the response tells the patient `routed_to: "support"`.

The handler's own docstring justifies firing no notification with "the row
persists and is reviewable either way". These tests ask who can review it.

The answer, run rather than read: nobody, and the reason is a surface split.
The report is filed on the MOBILE app, where `about_safety` is registered. The
support router — list conversations, read messages, resolve — is registered only
on the WEB app, and every one of its routes is scoped to `current_user.id`. So
the patient who filed it has no route that shows it, and a clinic admin, who
does have the route, is shown only their own conversations and therefore sees
nothing. `SupportConversation` has no assignee, no priority and no SLA either;
its own docstring calls it "AI Support conversation between user and bot", which
is what it is, and it is also where "contact support" lands.

The clinical half of this row is genuinely strong and is not what these tests
cover: 68 tests across the support round-trip, tenant isolation, the escalation
policy and the critical-alert escalation clock pass, and an unacknowledged
critical alert really does escalate to a second recipient on a deadline.

Requires Postgres.
"""
from tests.session_cookies import access_token as _session_access_token
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "postgresql" not in os.environ.get("TEST_DATABASE_URL", ""),
        reason="needs the real clinic/user/patient foreign keys",
    ),
]

from fastapi.testclient import TestClient

from app.core.security import get_password_hash
from tests.support import throwaway_password
from app.bootstrap.mobile_app import create_mobile_app
from app.db.database import SessionLocal
from app.main import app as web_app
from app.models.support import SupportConversation

PWD = throwaway_password()
PATIENT_PHONE = "+998945200001"
ADMIN_PHONE = "+998945200002"
SLUG = "support_gate"


def _login(phone, served_app=None, slug=SLUG):
    client = TestClient(served_app if served_app is not None else web_app)
    r = client.post(
        "/api/auth/login", json={"phone": phone, "password": PWD}, headers={"X-Clinic-Slug": slug}
    )
    assert r.status_code == 200, f"login {phone}: {r.text[:200]}"
    client.cookies.clear()
    return client, {
        "Authorization": f"Bearer {_session_access_token(r)}",
        "X-Clinic-Slug": slug,
    }


@pytest.fixture
def reported_problem():
    """One patient files one technical report. Yields the clinic id."""
    from app.models.clinic import Clinic
    from app.models.patient import Patient
    from app.models.user import User

    db = SessionLocal()
    try:
        clinic = Clinic(slug=SLUG, name="Support Gate")
        db.add(clinic)
        db.flush()

        def user(phone, name, role):
            u = User(role=role, is_active=True, hashed_password=get_password_hash(PWD))
            u.phone = phone
            u.full_name = name
            db.add(u)
            db.flush()
            return u

        patient_user = user(PATIENT_PHONE, "Reporter", "patient")
        user(ADMIN_PHONE, "Clinic Admin", "admin")
        db.add(
            Patient(
                clinic_id=clinic.id,
                user_id=patient_user.id,
                enrollment_status="active",
                diagnosis="knee",
            )
        )
        db.commit()
        clinic_id = clinic.id
    finally:
        db.close()

    client, headers = _login(PATIENT_PHONE, create_mobile_app())
    filed = client.post(
        "/api/patient/safety-reports",
        headers=headers,
        json={
            "kind": "technical",
            "message": "The exercise video will not play and the app freezes.",
            "context": {"screen": "plan", "app_version": "1.4.2"},
        },
    )
    assert filed.status_code == 201, f"{filed.status_code} {filed.text[:200]}"
    assert filed.json()["routed_to"] == "support"
    assert filed.json()["kind"] == "technical"
    return clinic_id


def test_the_report_is_persisted_as_an_open_conversation(reported_problem):
    """The half that works: the row exists, in the right clinic, still open."""
    db = SessionLocal()
    try:
        rows = (
            db.query(SupportConversation)
            .filter(SupportConversation.clinic_id == reported_problem)
            .all()
        )
        assert len(rows) == 1
        assert rows[0].status == "active"
        assert rows[0].messages[0].sender_role == "user"
        assert "will not play" in rows[0].messages[0].content
    finally:
        db.close()


def test_the_app_it_was_filed_from_cannot_show_it_back(reported_problem):
    """The patient files on mobile and the support router is not on mobile.

    Asserted against the served OpenAPI documents of both applications, which
    is where the split actually lives: whatever the web app offers, the mobile
    client has no route to reach it.
    """
    mobile_paths = set(create_mobile_app().openapi()["paths"])
    web_paths = set(web_app.openapi()["paths"])

    assert "/api/patient/safety-reports" in mobile_paths, "the report is filed on mobile"
    assert "/api/support/conversations" in web_paths, "and read on the web"
    assert not [p for p in mobile_paths if p.startswith("/api/support")], (
        "the mobile app has no support route, so the reporter cannot reopen "
        "what they filed"
    )


def test_somebody_other_than_the_reporter_can_see_it(reported_problem):
    """The invariant the screen's own promise implies.

    A clinic admin, in the same clinic, with the broadest role the product has,
    asks for the support queue on the surface that actually has one. If "routed
    to support" means anything, this is the smallest possible version of
    somebody receiving it.
    """
    client, headers = _login(ADMIN_PHONE)
    listed = client.get("/api/support/conversations", headers=headers)
    assert listed.status_code == 200, listed.text[:200]
    assert len(listed.json()) >= 1, "nobody but the reporter can see the report"


def test_the_conversation_carries_nothing_to_triage_with(reported_problem):
    """The root, so the gap is not read as a missing screen.

    A queue needs somewhere to put the answers: who owns this, how urgent is it,
    when is it due. The model has status, resolved_at and timestamps — and no
    assignee, no priority, no due date, no clinic-staff or vendor role. Adding a
    staff-facing list view would have nothing to sort by.
    """
    columns = set(SupportConversation.__table__.columns.keys())
    assert columns == {
        "id",
        "user_id",
        "clinic_id",
        "status",
        "resolved_at",
        "created_at",
        "updated_at",
    }, f"the model changed; re-derive what a triage queue would need: {sorted(columns)}"


# ── the queue has to be somebody's, and only theirs ─────────────────────────
#
# Giving staff their clinic's queue instead of their own threads is exactly the
# change that can leak another clinic's reports, so the isolation below is
# asserted against a SECOND CLINIC THAT HAS ITS OWN REPORT rather than against an
# empty database. With one clinic every one of these tests passes whether or not
# the clinic predicate survives, which is the shape of a test that proves nothing.
#
# Two of the three support routes did not filter on clinic AT ALL before this --
# they matched on user_id alone, which was containment only for as long as every
# route was scoped to one user.

SLUG_B = "support_gate_b"
PATIENT_B_PHONE = "+998945200003"
ADMIN_B_PHONE = "+998945200004"
OTHER_PATIENT_PHONE = "+998945200005"


def _file_report(phone, slug, message):
    client, headers = _login(phone, create_mobile_app(), slug)
    filed = client.post(
        "/api/patient/safety-reports",
        headers=headers,
        json={
            "kind": "technical",
            "message": message,
            "context": {"screen": "plan", "app_version": "1.4.2"},
        },
    )
    assert filed.status_code == 201, f"{filed.status_code} {filed.text[:200]}"
    return filed


def _conversation_id_in(clinic_id):
    db = SessionLocal()
    try:
        return (
            db.query(SupportConversation)
            .filter(SupportConversation.clinic_id == clinic_id)
            .one()
            .id
        )
    finally:
        db.close()


@pytest.fixture
def two_clinics_each_with_a_report():
    """Two clinics, each with a reporter, an admin and one filed report.

    Clinic A also carries a SECOND patient who filed nothing, because "staff see
    the clinic" must not quietly become "everybody sees the clinic".
    """
    from app.models.clinic import Clinic
    from app.models.patient import Patient
    from app.models.user import User

    db = SessionLocal()
    try:

        def clinic(slug, name):
            c = Clinic(slug=slug, name=name)
            db.add(c)
            db.flush()
            return c

        def user(phone, name, role):
            u = User(role=role, is_active=True, hashed_password=get_password_hash(PWD))
            u.phone = phone
            u.full_name = name
            db.add(u)
            db.flush()
            return u

        a, b = clinic(SLUG, "Support Gate A"), clinic(SLUG_B, "Support Gate B")
        reporter_a = user(PATIENT_PHONE, "Reporter A", "patient")
        bystander_a = user(OTHER_PATIENT_PHONE, "Bystander A", "patient")
        user(ADMIN_PHONE, "Admin A", "admin")
        reporter_b = user(PATIENT_B_PHONE, "Reporter B", "patient")
        user(ADMIN_B_PHONE, "Admin B", "admin")

        for u, c in ((reporter_a, a), (bystander_a, a), (reporter_b, b)):
            db.add(
                Patient(
                    clinic_id=c.id,
                    user_id=u.id,
                    enrollment_status="active",
                    diagnosis="knee",
                )
            )
        db.commit()
        ids = {
            "a": a.id,
            "b": b.id,
            "reporter_a": reporter_a.id,
            "reporter_b": reporter_b.id,
        }
    finally:
        db.close()

    _file_report(PATIENT_PHONE, SLUG, "Clinic A: the exercise video will not play.")
    _file_report(PATIENT_B_PHONE, SLUG_B, "Clinic B: the upload keeps failing.")
    return ids


def test_the_admin_is_shown_their_own_clinics_report(two_clinics_each_with_a_report):
    """The invariant, stated positively: somebody other than the author has it."""
    ids = two_clinics_each_with_a_report
    client, headers = _login(ADMIN_PHONE)
    listed = client.get("/api/support/conversations", headers=headers)
    assert listed.status_code == 200, listed.text[:200]
    assert [c["user_id"] for c in listed.json()] == [ids["reporter_a"]]


def test_the_queue_stops_at_the_clinic_boundary(two_clinics_each_with_a_report):
    """And the negative half, which only means anything because clinic B filed."""
    ids = two_clinics_each_with_a_report
    client, headers = _login(ADMIN_PHONE)
    listed = client.get("/api/support/conversations", headers=headers).json()
    assert ids["reporter_b"] not in [c["user_id"] for c in listed], (
        "clinic A's admin was shown clinic B's reporter"
    )


def test_staff_cannot_reach_another_clinics_conversation_by_id(two_clinics_each_with_a_report):
    """Not listing it is not enough; the id is guessable."""
    b_id = _conversation_id_in(two_clinics_each_with_a_report["b"])
    client, headers = _login(ADMIN_PHONE)
    assert client.get(f"/api/support/conversation/{b_id}/messages", headers=headers).status_code == 404
    assert client.post(f"/api/support/conversation/{b_id}/resolve", headers=headers).status_code == 404


def test_a_patient_is_not_handed_the_queue(two_clinics_each_with_a_report):
    """The broadening is for staff. A patient still sees their own and no more."""
    client, headers = _login(OTHER_PATIENT_PHONE)
    listed = client.get("/api/support/conversations", headers=headers)
    assert listed.status_code == 200, listed.text[:200]
    assert listed.json() == [], "a patient was shown a clinic-mate's support report"


def test_staff_can_read_the_words_that_were_reported(two_clinics_each_with_a_report):
    """Listing a row is not receiving a report. The text has to be legible."""
    a_id = _conversation_id_in(two_clinics_each_with_a_report["a"])
    client, headers = _login(ADMIN_PHONE)
    msgs = client.get(f"/api/support/conversation/{a_id}/messages", headers=headers)
    assert msgs.status_code == 200, msgs.text[:200]
    assert "will not play" in msgs.json()[0]["content"]


def test_staff_can_close_what_they_have_dealt_with(two_clinics_each_with_a_report):
    """Receiving it means being able to finish it, not only to look at it."""
    a_id = _conversation_id_in(two_clinics_each_with_a_report["a"])
    client, headers = _login(ADMIN_PHONE)
    done = client.post(f"/api/support/conversation/{a_id}/resolve", headers=headers)
    assert done.status_code == 200, done.text[:200]

    db = SessionLocal()
    try:
        assert db.get(SupportConversation, a_id).status == "resolved"
    finally:
        db.close()
