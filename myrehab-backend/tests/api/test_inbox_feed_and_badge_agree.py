"""The mobile app may drop /inbox/unread-count and read unread_count from /inbox/.

That holds only while the two count unread the same way, and only for a feed
call without category or severity filters, which narrow the feed's counters.
"""

from app.models.notification import Notification
from app.models.user import User
from tests.doctor_api_harness import client, db_session, seed_doctor  # noqa: F401


def test_the_feed_and_the_badge_agree(client, db_session):
    test_client, auth_as = client
    ctx = seed_doctor(db_session, patients=1)
    patient_user = db_session.get(User, ctx.patients[0].user_id)

    auth_as(patient_user, clinic_id=ctx.clinic.id)
    raised = test_client.post(
        "/api/alerts/",
        json={"type": "red_flag", "message": "Sudden weakness", "severity": "critical"},
    )
    assert raised.status_code == 200, raised.text

    doctor_id = ctx.doctor_user.id
    db_session.add_all(
        [
            Notification(user_id=doctor_id, title="New", body="x", notification_type="doctor_message"),
            Notification(user_id=doctor_id, title="Read", body="x", notification_type="doctor_message", status="read"),
            Notification(user_id=doctor_id, title="Gone", body="x", notification_type="doctor_message", status="archived"),
        ]
    )
    db_session.commit()

    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)
    feed = test_client.get("/api/inbox/").json()
    badge = test_client.get("/api/inbox/unread-count").json()

    assert feed["unread_count"] == badge["unread_count"] >= 2  # the alert + "New"
