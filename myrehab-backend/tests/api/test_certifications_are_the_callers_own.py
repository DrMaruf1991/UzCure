"""`/api/certifications/expiring` returned EVERY user's expiring certificates.

It filtered on date and status and never on the caller, so any signed-in user
(a patient on the mobile app included) received other doctors' names,
certificate numbers and user ids. Its sibling `/my` was always scoped.
"""

from datetime import date, timedelta

from app.api.endpoints.certifications import get_expiring_certifications
from app.models.certification import Certification
from app.models.user import User
from tests.doctor_api_harness import db_session  # noqa: F401


def test_expiring_lists_only_the_callers_certifications(db_session):
    me, other = User(role="doctor", is_active=True), User(role="doctor", is_active=True)
    db_session.add_all([me, other])
    db_session.flush()
    for owner in (me, other):
        db_session.add(
            Certification(
                user_id=owner.id,
                certification_name="BLS",
                issuing_body="AHA",
                issue_date=date.today() - timedelta(days=700),
                expiry_date=date.today() + timedelta(days=10),
                status="active",
            )
        )
    db_session.commit()

    certs = get_expiring_certifications(days=30, current_user=me, db=db_session)

    assert [c.user_id for c in certs] == [me.id]
