"""A resolved or acknowledged notice is read: in the feed, the badge and the severity totals."""

from datetime import datetime, timezone

from app.models.notification import Notification
from tests.doctor_api_harness import client, db_session, seed_doctor  # noqa: F401


def _seed(db_session, ctx):
    uid = ctx.doctor_user.id
    db_session.add_all(
        [
            Notification(user_id=uid, title="Open", body="x", notification_type="doctor_message", priority="critical"),
            Notification(
                user_id=uid, title="Resolved", body="x", notification_type="doctor_message",
                priority="critical", status="queued", is_resolved=True,
            ),
            Notification(
                user_id=uid, title="Acked", body="x", notification_type="doctor_message",
                priority="critical", status="queued", acknowledged_at=datetime.now(timezone.utc),
            ),
        ]
    )
    db_session.commit()


def test_resolved_notice_is_read_and_resolved_in_feed(client, db_session):
    test_client, auth_as = client
    ctx = seed_doctor(db_session, patients=1)
    _seed(db_session, ctx)
    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)
    items = {i["title"]: i for i in test_client.get("/api/inbox/").json()["items"]}
    assert items["Resolved"]["is_read"] and items["Resolved"]["is_resolved"]
    assert items["Acked"]["is_read"]
    assert not items["Open"]["is_read"]


def test_resolved_notice_not_in_unread_count_or_severity_totals(client, db_session):
    test_client, auth_as = client
    ctx = seed_doctor(db_session, patients=1)
    _seed(db_session, ctx)
    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)
    badge = test_client.get("/api/inbox/unread-count").json()
    assert badge["unread_count"] == 1
    assert badge["by_severity"].get("critical", 0) == 1


def test_feed_and_badge_agree(client, db_session):
    test_client, auth_as = client
    ctx = seed_doctor(db_session, patients=1)
    _seed(db_session, ctx)
    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)
    feed = test_client.get("/api/inbox/").json()
    badge = test_client.get("/api/inbox/unread-count").json()
    assert feed["unread_count"] == badge["unread_count"] == 1
    crit = next(r for r in feed["severity_totals"] if r["severity"] == "critical")
    assert crit["unread"] == badge["by_severity"]["critical"] == 1
