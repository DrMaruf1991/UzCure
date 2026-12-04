"""Awaited service methods do their database work off the event loop (P2-T15).

The event-loop ratchet (test_no_async_blocking_db.py) sees a route and the
module-level helpers it awaits, not the methods of an object it awaits. It
trusts every constructor in _SESSION_FREE_CONSTRUCTORS to do its I/O through
db_in_thread; these tests hold each such class to that, and hold the two
evidence-search routes that await PubMedService.search.

Push delivery (P2-T17) claims a push in one short transaction, sends it with
no session, and records the outcome in a second one. The tests below hold it
to that, and to what happens when the process dies between claim and record.
"""

from __future__ import annotations

import asyncio
import os
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import event
from sqlalchemy.engine import Engine

from app.db.database import SessionLocal, engine
from app.models.notification import Notification, NotificationPreference
from app.models.user import User
from app.services.notification_push_delivery import (
    RETRY_BACKOFF,
    deliver_prepared_pushes,
    due_push_filter,
)
from app.services.notification_service import (
    MAX_DELIVERY_ATTEMPTS,
    NotificationService,
    PushOutcome,
)
from app.services.rehab.retraction_watchdog import RetractionWatchdog
from tests.support import ensure_referenced_rows
from tests.fixture_schema import create_tables

# High and unique to this file: the SQLite test database is shared.
_RECIPIENT = 90470


class _RecordingSession:
    """Answers every query with no rows and records the thread of each round trip."""

    def __init__(self):
        self.threads: list[int] = []
        self.added: list = []

    def query(self, *_):
        self.threads.append(threading.get_ident())
        return self

    def filter(self, *_):
        return self

    def all(self):
        return []

    def add(self, row):
        self.added.append(row)

    def commit(self):
        self.threads.append(threading.get_ident())


@pytest.mark.asyncio
async def test_the_retraction_scan_does_its_database_work_off_the_event_loop(monkeypatch):
    from app.services import registry_index
    from app.services.rehab import retraction_watchdog

    # Unit-only admission seam: retain pipeline threading coverage while real
    # background source authority remains unsupported and tested separately.
    monkeypatch.setattr(retraction_watchdog, "require_background_source_authority", lambda: None)

    # get_all_exercises's real shape: a dict keyed by exercise id. A list here
    # hid that the scan iterated the keys and never read exercise evidence.
    monkeypatch.setattr(
        registry_index,
        "get_all_exercises",
        lambda: {"ex-1": {"exercise_id": "ex-1", "evidence_source": "PMID: 12345678"}},
    )

    async def one_retraction(self, pmids):
        return {pmid: {"title": "Retracted: a trial"} for pmid in pmids}

    monkeypatch.setattr(RetractionWatchdog, "_check_pubmed_retractions", one_retraction)
    db = _RecordingSession()

    stats = await RetractionWatchdog(db).run_full_scan()

    assert stats["retractions_found"] == 1
    assert [row.impacted_exercise_ids for row in db.added] == [["ex-1"]]
    # Each read ends its transaction in its own hop (P2-T18 follow-up, O1).
    assert len(db.threads) == 5, "chunk scan and known lookup, each committed, then the commit"
    assert threading.get_ident() not in db.threads, "the scan used the session on the loop"


def _wipe_pushes(db) -> None:
    db.query(Notification).filter(Notification.user_id == _RECIPIENT).delete()
    db.query(NotificationPreference).filter(NotificationPreference.user_id == _RECIPIENT).delete()
    db.commit()


@pytest.fixture
def due_push():
    """One committed, due push intent and its recipient's live FCM token: what
    staging leaves behind. Yields its (notification_id, recipient_id) identity."""
    create_tables(
        engine,
        [User.__table__, Notification.__table__, NotificationPreference.__table__],
    )
    with SessionLocal() as db:
        _wipe_pushes(db)
        ensure_referenced_rows(db, user_id=_RECIPIENT, role="doctor")
        db.add(NotificationPreference(user_id=_RECIPIENT, push_enabled=True, push_token="live"))
        notif = Notification(
            user_id=_RECIPIENT,
            title="Synthetic alert",
            body="b",
            notification_type="patient_alert",
            priority="critical",
            status="pending",
            delivery_state="queued",
            delivery_attempts=0,
            eligible_at=datetime.now(timezone.utc),
        )
        db.add(notif)
        db.commit()
        identity = (notif.id, _RECIPIENT)
    yield identity
    with SessionLocal() as db:
        _wipe_pushes(db)


def _row(identity) -> Notification:
    with SessionLocal() as db:
        return db.get(Notification, identity[0])


def _is_due(identity) -> bool:
    with SessionLocal() as db:
        due = db.query(Notification.id).filter(
            Notification.id == identity[0], due_push_filter(datetime.now(timezone.utc))
        )
        return due.first() is not None


def _backdate_last_attempt(identity, by) -> None:
    """Move the clock past the retry backoff without sleeping."""
    with SessionLocal() as db:
        row = db.get(Notification, identity[0])
        if row.last_attempt_at is not None:
            row.last_attempt_at = row.last_attempt_at - by
            db.commit()


async def _accepted(self, token, title, body, data=None):
    return PushOutcome(True, "fcm")


@pytest.mark.asyncio
async def test_notification_routing_stages_and_commits_off_the_event_loop(monkeypatch, due_push):
    """notify_async is what seven routes await. Staging writes the notification
    rows and commits the caller's transaction with the caller's session. Push
    delivery then claims and records each prepared push on sessions of its own,
    and none of that SQL may run on the loop either."""
    from app.services.notification_router import UnifiedNotificationRouter, notify_async

    threads: list[int] = []

    def staged(self, event, *, prepare_push=False, own_transaction=True):
        threads.append(threading.get_ident())
        return {
            "event_type": event.event_type,
            "channels_succeeded": [],
            "errors": [],
            "_push_notifications": [due_push],
        }

    monkeypatch.setattr(UnifiedNotificationRouter, "route_sync", staged)
    monkeypatch.setattr(NotificationService, "_send_fcm", _accepted)

    with SessionLocal() as db, _sql_on_the_event_loop() as on_loop:
        result = await notify_async(db, "general", doctor_user_id=1, title="t", body="b")

    assert result["event_type"] == "general"
    assert threads, "the router must still stage the event"
    assert threading.get_ident() not in threads, "staging ran on the event loop"
    assert result["channels_succeeded"] == ["push"], result["errors"]
    assert _row(due_push).delivery_state == "sent"
    assert on_loop == [], f"SQL on the event loop: {on_loop}"


@pytest.mark.asyncio
async def test_no_transaction_is_open_while_the_provider_is_awaited(monkeypatch, due_push):
    """Production has 35 usable PostgreSQL connections. A connection held
    idle-in-transaction across an FCM round trip is one the pool cannot lend."""
    checked_out_before = engine.pool.checkedout()
    seen = []

    async def fcm(self, token, title, body, data=None):
        # All the FCM client could see: its service's session, and the pool.
        # The first is False by construction while delivery sends on
        # NotificationService(None); it read True before P2-T17 and catches a
        # claim session handed back in. connections_held covers every session.
        seen.append(
            {
                "session_in_transaction": self.db is not None and self.db.in_transaction(),
                "connections_held": engine.pool.checkedout() - checked_out_before,
            }
        )
        return PushOutcome(True, "fcm")

    monkeypatch.setattr(NotificationService, "_send_fcm", fcm)

    result = await deliver_prepared_pushes(engine, [due_push])

    assert result == {"channels_succeeded": ["push"], "errors": []}
    assert seen == [{"session_in_transaction": False, "connections_held": 0}]


def _push_target():
    with SessionLocal() as db:
        prefs = db.query(NotificationPreference).filter_by(user_id=_RECIPIENT).one()
        return prefs.push_token, prefs.push_platform


@pytest.mark.asyncio
async def test_a_dead_token_is_cleared_by_the_record_step(monkeypatch, due_push):
    """Left in place, a dead token fails every later push, and each failure
    lands in `failed`: the metric that is meant to mean an outage."""

    async def dead(self, token, title, body, data=None):
        return PushOutcome(False, "fcm", "unregistered", retryable=False, token_dead=True)

    monkeypatch.setattr(NotificationService, "_send_fcm", dead)

    assert await deliver_prepared_pushes(engine, [due_push]) == {
        "channels_succeeded": [],
        "errors": [],
    }
    assert _push_target() == (None, None)
    assert _row(due_push).delivery_state == "failed"


@pytest.mark.asyncio
async def test_a_token_registered_during_the_send_survives_its_predecessors_death(
    monkeypatch, due_push
):
    async def dead_after_reregister(self, token, title, body, data=None):
        with SessionLocal() as db:
            prefs = db.query(NotificationPreference).filter_by(user_id=_RECIPIENT).one()
            prefs.push_token = "fresh"
            db.commit()
        return PushOutcome(False, "fcm", "unregistered", retryable=False, token_dead=True)

    monkeypatch.setattr(NotificationService, "_send_fcm", dead_after_reregister)

    await deliver_prepared_pushes(engine, [due_push])
    assert _push_target()[0] == "fresh"


@pytest.mark.skipif(
    "postgresql" not in os.environ.get("TEST_DATABASE_URL", ""),
    reason="real PostgreSQL required: SQLite ignores FOR UPDATE SKIP LOCKED",
)
@pytest.mark.asyncio
async def test_two_concurrent_dispatchers_send_one_push_once(monkeypatch, due_push):
    sends = []
    prepare = NotificationService.prepare_retry

    def slow_prepare(self, notif):
        time.sleep(0.35)  # hold the claim's row lock while the other claimer looks
        return prepare(self, notif)

    async def fcm(self, token, title, body, data=None):
        sends.append(token)
        return PushOutcome(True, "fcm")

    monkeypatch.setattr(NotificationService, "prepare_retry", slow_prepare)
    monkeypatch.setattr(NotificationService, "_send_fcm", fcm)

    results = await asyncio.gather(
        deliver_prepared_pushes(engine, [due_push]),
        deliver_prepared_pushes(engine, [due_push]),
    )

    assert sends == ["live"]
    assert sorted(result["channels_succeeded"] for result in results) == [[], ["push"]]
    assert all(result["errors"] == [] for result in results)


@pytest.mark.asyncio
async def test_a_notification_read_while_its_push_is_in_flight_stays_read(monkeypatch, due_push):
    """The row is no longer locked across the send, so the inbox can mark it
    read meanwhile. The record must not turn it back to `sent`; under the old
    lock the read waited and landed last."""

    async def read_during_send(self, token, title, body, data=None):
        with SessionLocal() as db:
            row = db.get(Notification, due_push[0])
            row.status, row.read_at = "read", datetime.now(timezone.utc)
            db.commit()
        return PushOutcome(True, "fcm")

    monkeypatch.setattr(NotificationService, "_send_fcm", read_during_send)

    assert (await deliver_prepared_pushes(engine, [due_push]))["channels_succeeded"] == ["push"]
    row = _row(due_push)
    assert (row.status, row.delivery_state) == ("read", "sent")


@pytest.mark.asyncio
async def test_a_push_orphaned_between_claim_and_record_is_sent_once_after_the_backoff(
    monkeypatch, due_push
):
    """The process dies mid-send, modelled as the send being cancelled: the
    claim is committed and the record never runs. The row must be neither
    lost nor sent again while it might still be in flight."""
    sends = []

    async def dies(self, token, title, body, data=None):
        sends.append(token)
        raise asyncio.CancelledError  # shutdown: nothing after this line runs

    monkeypatch.setattr(NotificationService, "_send_fcm", dies)
    with pytest.raises(asyncio.CancelledError):
        await deliver_prepared_pushes(engine, [due_push])

    orphan = _row(due_push)
    assert (orphan.delivery_state, orphan.delivery_attempts) == ("retrying", 1)
    assert orphan.delivery_error == "outcome_unrecorded"
    assert await deliver_prepared_pushes(engine, [due_push]) == {
        "channels_succeeded": [],
        "errors": [],
    }, "inside the backoff the orphan may still be in flight: no second send"
    assert sends == ["live"]

    _backdate_last_attempt(due_push, RETRY_BACKOFF)
    assert _is_due(due_push), "after the backoff the sweeper's filter selects it again"
    monkeypatch.setattr(NotificationService, "_send_fcm", _accepted)
    assert await deliver_prepared_pushes(engine, [due_push]) == {
        "channels_succeeded": ["push"],
        "errors": [],
    }
    sent = _row(due_push)
    assert (sent.delivery_state, sent.delivery_attempts, sent.delivery_error) == ("sent", 2, None)


@pytest.mark.asyncio
async def test_a_push_that_keeps_dying_mid_send_is_sent_at_most_the_attempt_cap(
    monkeypatch, due_push
):
    sends = []

    async def dies(self, token, title, body, data=None):
        sends.append(token)
        raise asyncio.CancelledError

    monkeypatch.setattr(NotificationService, "_send_fcm", dies)
    for _ in range(MAX_DELIVERY_ATTEMPTS + 2):
        try:
            await deliver_prepared_pushes(engine, [due_push])
        except asyncio.CancelledError:
            pass
        _backdate_last_attempt(due_push, RETRY_BACKOFF)

    assert len(sends) == MAX_DELIVERY_ATTEMPTS
    parked = _row(due_push)
    assert (parked.delivery_state, parked.delivery_attempts, parked.delivery_error) == (
        "failed",
        MAX_DELIVERY_ATTEMPTS,
        "outcome_unrecorded",
    )
    assert not _is_due(due_push)


@pytest.mark.asyncio
async def test_the_push_sweeper_scans_for_due_pushes_off_the_event_loop(monkeypatch, due_push):
    """The scheduler runs push_retry_sweeper_job on the application's loop."""
    from app.services import notification_push_delivery
    from app.services.notification_jobs import push_retry_sweeper_job

    handed = []

    async def deliver(bind, identities):
        handed.extend(tuple(identity) for identity in identities)
        return {"channels_succeeded": [], "errors": []}

    monkeypatch.setattr(notification_push_delivery, "deliver_prepared_pushes", deliver)

    with _sql_on_the_event_loop() as on_loop:
        await push_retry_sweeper_job()

    assert due_push in handed
    assert on_loop == [], f"SQL on the event loop: {on_loop}"


@pytest.mark.asyncio
async def test_send_notification_runs_no_sql_on_the_loop_and_holds_no_transaction_across_the_send(
    monkeypatch, due_push
):
    """NotificationService is exempt as a constructor (P2-T18): send_notification,
    which the tier-2 and digest jobs await, writes its row, commits, and records
    the outcome in the threadpool."""
    checked_out_before = engine.pool.checkedout()
    seen = []

    async def fcm(self, token, title, body, data=None):
        seen.append((self.db.in_transaction(), engine.pool.checkedout() - checked_out_before))
        return PushOutcome(True, "fcm")

    monkeypatch.setattr(NotificationService, "_send_fcm", fcm)

    with SessionLocal() as db, _sql_on_the_event_loop() as on_loop:
        result = await NotificationService(db).send_notification(
            user_id=_RECIPIENT, title="t", body="b"
        )

    assert on_loop == [], f"SQL on the event loop: {on_loop[:5]}"
    assert seen == [(False, 0)], "a transaction or connection was held across the send"
    assert (result["channels"], result["delivery_state"]) == (["push"], "sent")


@pytest.mark.asyncio
async def test_send_notification_clears_a_dead_token_in_its_record_step(monkeypatch, due_push):
    """_deliver now blanks only a snapshot; the second transaction clears the row."""

    async def dead(self, token, title, body, data=None):
        return PushOutcome(False, "fcm", "unregistered", retryable=False, token_dead=True)

    monkeypatch.setattr(NotificationService, "_send_fcm", dead)

    with SessionLocal() as db:
        result = await NotificationService(db).send_notification(
            user_id=_RECIPIENT, title="t", body="b"
        )

    assert result["delivery_state"] == "failed"
    assert _push_target() == (None, None)


@contextmanager
def _sql_on_the_event_loop():
    """Collect every SQL statement executed on a thread that runs an event loop."""
    statements: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany):
        try:
            asyncio.get_running_loop()
        except RuntimeError:  # a worker thread: off the loop
            return
        statements.append(statement)

    event.listen(Engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(Engine, "before_cursor_execute", record)


class _NcbiReply:
    def __init__(self, payload=None, text=""):
        self._payload = payload
        self.text = text

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


_PMID = "12345678"


async def _one_recent_systematic_review(client, url, *, params):
    if url.endswith("esearch.fcgi"):
        return _NcbiReply({"esearchresult": {"idlist": [_PMID]}})
    if url.endswith("esummary.fcgi"):
        summary = {
            "title": "A systematic review of knee rehabilitation",
            "pubtype": ["Systematic Review"],
            "pubdate": str(datetime.now().year),
            "source": "J Rehabil",
        }
        return _NcbiReply({"result": {_PMID: summary}})
    return _NcbiReply(
        text=(
            "<PubmedArticleSet><PubmedArticle><MedlineCitation>"
            f"<PMID>{_PMID}</PMID><Article><Abstract>"
            "<AbstractText>Supervised exercise reduced pain.</AbstractText>"
            "</Abstract></Article></MedlineCitation></PubmedArticle></PubmedArticleSet>"
        )
    )


@pytest.mark.asyncio
async def test_the_evidence_search_routes_run_no_sql_on_the_event_loop(monkeypatch):
    """service_hub.search_pubmed and get_evidence_level await PubMedService.search,
    a method the ratchet cannot follow. They build the service without a
    session, so its MeSH lookup and retraction filter issue no query; this
    fails if either route starts querying on the loop."""
    from app.api.endpoints import service_hub
    from app.services.rehab import pubmed_service

    monkeypatch.setattr(pubmed_service, "_aget_with_retry", _one_recent_systematic_review)
    user = SimpleNamespace(id=1, role="doctor")

    with _sql_on_the_event_loop() as on_loop:
        found = await service_hub.search_pubmed(
            condition="knee osteoarthritis", intervention="exercise", current_user=user
        )
        level = await service_hub.get_evidence_level(
            exercise="squat", condition="knee osteoarthritis", current_user=user
        )

    assert found["result_count"] == 1, "the search pipeline must run end to end"
    assert level["total_results"] == 1
    assert on_loop == [], f"SQL on the event loop: {on_loop}"


@pytest.mark.asyncio
async def test_pubmed_search_given_a_session_queries_it_off_the_loop(monkeypatch):
    """PubMedService is exempt as a constructor (P2-T18). Given a session, as
    the journal-feed and EB-ingestion jobs give it, search's MeSH lookup and
    retraction filter query it in the threadpool."""
    from app.services.rehab import pubmed_service

    filtered_on = []
    real_filter = pubmed_service.filter_retracted

    def recording_filter(db, articles):
        filtered_on.append(threading.get_ident())
        return real_filter(db, articles)

    monkeypatch.setattr(pubmed_service, "_aget_with_retry", _one_recent_systematic_review)
    monkeypatch.setattr(pubmed_service, "filter_retracted", recording_filter)

    with SessionLocal() as db, _sql_on_the_event_loop() as on_loop:
        articles, _ = await pubmed_service.PubMedService(db).search(
            condition="knee osteoarthritis", icd10_code="M17.0"
        )

    assert [a.pmid for a in articles] == [_PMID], "the search pipeline must run end to end"
    assert filtered_on and threading.get_ident() not in filtered_on
    assert on_loop == [], f"SQL on the event loop: {on_loop}"
