"""A revoked caregiver must lose the WRITE path too, not just the read path.

THE DEFECT THIS PINS
--------------------
`GET /my/alerts` (caregivers.py:335) scopes the caregiver's links with
`CaregiverLink.is_active == True`. `POST /my/alerts/{alert_id}/read`
(caregivers.py:384) resolved the SAME links with no `is_active` at all.

So a revoked caregiver could not LIST alerts but could still mark one read if
they knew the id. The read path and its write path disagreed about the same
relationship — the identical asymmetry found earlier the same day between
`check_ownership` and `verify_doctor_owns_patient`.

NOT REPRODUCED LIVE, and that is stated rather than glossed: constructing a
revoked caregiver with an outstanding alert on production is not justified for a
state flag that returns no PHI. The asymmetry is proven by file:line and by the
test below; the severity is low precisely because the endpoint returns
`StatusResponse` and no alert content. It matters because the next change to
that endpoint — returning the alert, say — would turn it into a leak.

ROOT: the conditions were hand-written at 14 call sites, so one could drift.
`active_caregiver_link_filter` now defines it once.

UPDATED when the Family access screen landed. The shared predicate for the
ALERT paths specifically is now `caregiver_alert_filter`, which keeps this
property for every clinical alert and carves out exactly one exception: the
notice telling a caregiver their access was withdrawn. That row is written
against the link it revokes, so an `is_active` filter would suppress the one
message the patient's screen promises gets through. The behavioural test below
pins both halves — the clinical alert stays refused, the notice does not.
"""

from __future__ import annotations

import inspect

from app.models.caregiver import CaregiverLink, active_caregiver_link_filter
from tests.fixture_schema import create_tables


def test_the_predicate_always_requires_an_active_link():
    for kw in ({}, {"caregiver_user_id": 5}, {"patient_id": 7}):
        clause = str(active_caregiver_link_filter(**kw))
        assert "is_active" in clause, f"is_active missing for {kw}"


def test_the_optional_keys_are_applied_when_given():
    c = str(active_caregiver_link_filter(caregiver_user_id=5, patient_id=7))
    assert "caregiver_user_id" in c and "patient_id" in c


def test_mark_alert_read_uses_the_shared_predicate():
    """THE FIX, at the seam that disagreed with its own read path."""
    from app.api.endpoints import caregivers

    src = inspect.getsource(caregivers.mark_alert_read)
    assert "caregiver_alert_filter" in src, "a revoked caregiver could still mark alerts read"
    assert "CaregiverLink.caregiver_user_id == int(user_id)).all()" not in src, (
        "the unguarded query must be gone, not merely supplemented"
    )


def test_the_alert_list_and_the_alert_write_agree():
    """The property that was violated: both paths must demand the same thing."""
    from app.api.endpoints import caregivers

    read_src = inspect.getsource(caregivers.get_caregiver_alerts)
    write_src = inspect.getsource(caregivers.mark_alert_read)
    assert "caregiver_alert_filter" in read_src and "caregiver_alert_filter" in write_src, (
        "the list and the mark-read path must resolve the caregiver's links "
        "through one predicate, or they drift apart again"
    )


def test_a_revoked_caregiver_reaches_the_notice_and_nothing_else():
    """Behavioural, not a substring: seed both kinds of row and read them back.

    The source checks above prove the two paths share a predicate. This proves
    what that predicate actually admits, which is the part that matters after
    the carve-out was added.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.models.caregiver import CaregiverAlert, caregiver_alert_filter

    engine = create_engine("sqlite://")
    create_tables(engine, (CaregiverLink.__table__, CaregiverAlert.__table__))
    session = sessionmaker(bind=engine)()
    try:
        link = CaregiverLink(
            patient_id=7, caregiver_user_id=99, caregiver_name="Kamola", is_active=False
        )
        session.add(link)
        session.flush()
        for alert_type in ("medication_missed", "access_revoked"):
            session.add(
                CaregiverAlert(
                    caregiver_link_id=link.id,
                    patient_id=7,
                    alert_type=alert_type,
                    severity="info",
                    title="t",
                    message="m",
                )
            )
        session.commit()

        readable = {
            row.alert_type
            for row in session.query(CaregiverAlert)
            .filter(caregiver_alert_filter(session, 99, require_alerts_flag=True))
            .all()
        }
        assert readable == {"access_revoked"}
    finally:
        session.close()


def test_the_model_exposes_is_active_for_the_predicate_to_use():
    assert hasattr(CaregiverLink, "is_active")
