"""A caregiver alert must carry the content its template holds.

Measured on production: GET /api/caregivers/my/alerts returned 20 alerts and all
20 had ``title: ""`` and ``message: ""``. The caregiver's reminders screen
rendered twenty identical cards reading

    MEDIUM
    Needs attention

— the severity and a generic status, with no patient, no event, no time and no
action. The rows were real ``medication_missed`` and ``adherence_nudge`` events
whose content lives in the notification template registry.

The cause is stated in NotificationEvent's own docstring: "Template-driven
emitters pass `template_key` (+ optional `template_params`); legacy emitters
pass `title`/`body` literals. Both modes coexist while we migrate call sites."
``_send_caregiver_notification`` read only the literals. Doctor and patient rows
go through ``_render_stored``, which resolves the template first, so those
recipients kept working and only the caregiver's copy was blank — which is why
this survived: the same event looked fine on every other surface.

These tests drive the router with a template-driven event and a legacy one, and
require that a caregiver ends up with readable text either way.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.db.database import Base, SessionLocal, engine
from tests.conftest_sqlite_helper import create_all_sqlite_safe
from app.models.caregiver import CaregiverAlert, CaregiverLink
from app.models.clinic import Clinic
from app.models.patient import Patient
from app.models.user import User
from app.services.notification_router import NotificationEvent, UnifiedNotificationRouter
from app.services.notification_templates import render


@pytest.fixture(autouse=True)
def _schema():
    """This module builds its own schema rather than inheriting another file's.

    _pg_build_schema returns early when TEST_DATABASE_URL is unset, so on SQLite
    a module without this fixture only passes when some earlier file in the run
    happened to create the tables. An order-dependent test is not a passing test.
    """
    create_all_sqlite_safe(engine, Base)


@pytest.fixture
def db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.rollback()
        db.close()


@pytest.fixture
def care_context(db_session):
    # Unique per test: the SQLite gate runs against a file database that
    # persists across tests in a module, so a fixed slug collides on the second.
    tag = uuid4().hex[:8]
    clinic = Clinic(name="Caregiver Copy Clinic", slug=f"caregiver-copy-{tag}", city="Tashkent", is_active=True)
    db_session.add(clinic)
    db_session.commit()

    patient_user = User(role="patient", is_active=True)
    caregiver_user = User(role="caregiver", is_active=True)
    db_session.add_all([patient_user, caregiver_user])
    db_session.commit()

    patient = Patient(clinic_id=clinic.id, user_id=patient_user.id, enrollment_status="active")
    db_session.add(patient)
    db_session.flush()

    link = CaregiverLink(
        caregiver_user_id=caregiver_user.id,
        patient_id=patient.id,
        caregiver_name="Dilnoza Karimova",
        can_receive_alerts=True,
        is_active=True,
    )
    db_session.add(link)
    db_session.commit()
    return {"patient": patient, "link": link, "caregiver_user": caregiver_user}


def _alerts_for(db_session, link_id):
    return db_session.query(CaregiverAlert).filter(CaregiverAlert.caregiver_link_id == link_id).all()


def test_template_driven_event_gives_the_caregiver_readable_text(care_context, db_session):
    """The production case: a template-driven emitter with no title/body literals."""
    router = UnifiedNotificationRouter(db_session)
    event = NotificationEvent(
        event_type="medication_missed",
        patient_id=care_context["patient"].id,
        severity="normal",
        template_key="medication_missed",
        template_params={"drug_name": "Aspirin 81 mg", "slot": "08:00"},
    )
    # Only the caregiver leg is under test; the doctor leg needs a doctor link.
    router._send_caregiver_notification(event)
    db_session.commit()

    alerts = _alerts_for(db_session, care_context["link"].id)
    assert len(alerts) == 1, f"expected one caregiver alert, got {len(alerts)}"
    alert = alerts[0]

    assert alert.title and alert.title.strip(), (
        "The caregiver alert has an empty title, so the reminders screen shows "
        "severity and nothing else — the defect this test exists for."
    )
    assert alert.message and alert.message.strip(), "The caregiver alert has an empty message."

    # And it must be the caregiver's template, not the patient's.
    expected_title, expected_body = render(
        "medication_missed_caregiver", "en", {"drug_name": "Aspirin 81 mg", "slot": "08:00"}
    )
    assert alert.title == (expected_title or "")[:200]
    assert alert.message == (expected_body or "")


def test_legacy_literal_event_still_works(care_context, db_session):
    """The other direction: emitters that pass literals must not regress."""
    router = UnifiedNotificationRouter(db_session)
    event = NotificationEvent(
        event_type="adherence_nudge",
        patient_id=care_context["patient"].id,
        severity="normal",
        title="Missed exercises",
        body="Sobir has not completed today's exercises.",
    )
    router._send_caregiver_notification(event)
    db_session.commit()

    alerts = _alerts_for(db_session, care_context["link"].id)
    assert len(alerts) == 1
    assert alerts[0].title == "Missed exercises"
    assert alerts[0].message == "Sobir has not completed today's exercises."


def test_no_caregiver_alert_is_ever_stored_blank(care_context, db_session):
    """The invariant, stated once: a row with no text is not a reminder.

    Whatever the emitter mode, a caregiver alert that carries neither a title nor
    a message tells its reader nothing at all, and twenty of them tell twenty
    readers nothing at all. This is the assertion that would have failed on the
    production data.
    """
    router = UnifiedNotificationRouter(db_session)
    for event in (
        NotificationEvent(
            event_type="medication_missed",
            patient_id=care_context["patient"].id,
            template_key="medication_missed",
            template_params={"patient_name": "Sobir", "medication": "Aspirin 81 mg"},
        ),
        NotificationEvent(
            event_type="adherence_nudge",
            patient_id=care_context["patient"].id,
            title="Missed exercises",
            body="Sobir has not completed today's exercises.",
        ),
    ):
        router._send_caregiver_notification(event)
    db_session.commit()

    blank = [
        a for a in _alerts_for(db_session, care_context["link"].id)
        if not (a.title or "").strip() and not (a.message or "").strip()
    ]
    assert not blank, f"{len(blank)} caregiver alert(s) stored with no readable text"


def test_caregiver_copy_is_addressed_to_the_caregiver(care_context, db_session):
    """A caregiver must not be addressed as if they were the patient.

    medication_missed targets the patient and fans out to their caregivers, so
    the event carries the patient-addressed template: "You haven't logged
    {drug_name} ({slot}) yet today. Take it if you still can, or mark it as
    done." Storing that on a caregiver's card tells the wrong person to take the
    medication.

    Filling the blank cards was necessary but not sufficient; this pins that
    what fills them is written for the person reading it.
    """
    router = UnifiedNotificationRouter(db_session)
    router._send_caregiver_notification(
        NotificationEvent(
            event_type="medication_missed",
            patient_id=care_context["patient"].id,
            template_key="medication_missed",
            template_params={"drug_name": "Aspirin 81 mg", "slot": "08:00"},
        )
    )
    db_session.commit()

    alert = _alerts_for(db_session, care_context["link"].id)[0]
    blob = f"{alert.title} {alert.message}"

    assert "you haven" not in blob.lower() and "take it if you still can" not in blob.lower(), (
        f"The caregiver card carries patient-addressed copy: {blob!r}"
    )
    # The parameters the emitter sends must all be filled — an unfilled token
    # would surface as a literal "{count}" on the card.
    assert "{" not in blob and "}" not in blob, f"Unrendered template token in {blob!r}"
    assert "Aspirin 81 mg" in blob and "08:00" in blob, (
        f"The caregiver card lost the drug or the slot: {blob!r}"
    )


def test_event_without_a_caregiver_variant_falls_back_to_its_own_template(care_context, db_session):
    """Only events with a caregiver variant are redirected; the rest are unchanged."""
    router = UnifiedNotificationRouter(db_session)
    router._send_caregiver_notification(
        NotificationEvent(
            event_type="vitals_missing",
            patient_id=care_context["patient"].id,
            template_key="vitals_missing",
            template_params={"patient_name": "Sobir"},
        )
    )
    db_session.commit()

    alert = _alerts_for(db_session, care_context["link"].id)[0]
    expected_title, expected_body = render("vitals_missing", "en", {"patient_name": "Sobir"})
    assert alert.title == (expected_title or "")[:200]
    assert alert.message == (expected_body or "")
