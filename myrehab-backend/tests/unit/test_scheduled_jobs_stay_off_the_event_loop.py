"""Scheduled jobs do their database work off the event loop (P2-T18).

AsyncIOScheduler runs every coroutine job on the application's event loop. A
synchronous query there stalls every request the process serves, for up to
pool_timeout (30 s) when the pool makes a checkout wait. The static ratchet
(test_no_async_blocking_db.py) sees a job's body; these tests run the cleared
jobs against the database and hold each to issuing no SQL on the loop and, for
the ones that push, to having no transaction open across the provider call.
"""

from __future__ import annotations

import asyncio
import threading
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.core.db_thread import db_in_thread, hop_executor
from app.db.database import Base, SessionLocal, engine
from app.models.doctor import Doctor
from app.models.notification import (
    Notification,
    NotificationCoalesceQueue,
    NotificationDigestQueue,
    NotificationPreference,
)
from app.services.notification_service import NotificationService, PushOutcome
from tests.conftest_sqlite_helper import create_all_sqlite_safe
from tests.support import ensure_referenced_rows
from tests.unit.test_awaited_database_work_stays_off_the_event_loop import _sql_on_the_event_loop

# High and unique to this file: the SQLite test database is shared.
_TIER2_DOCTOR = 90480
_DIGEST_DOCTOR = 90481
_BOARD_PREP_DOCTOR = 90483
_EDUCATION_PATIENT_USER = 90484
_ROUTED_DOCTOR = 90485


def _wipe(db, user_id) -> None:
    for model in (NotificationCoalesceQueue, NotificationDigestQueue, Notification):
        db.query(model).filter(model.user_id == user_id).delete()
    db.query(NotificationPreference).filter(NotificationPreference.user_id == user_id).delete()
    db.query(Doctor).filter(Doctor.user_id == user_id).delete()
    db.commit()


@pytest.fixture
def doctor():
    """A doctor per test id with a live FCM token; wiped before and after."""
    # All of them: loading a Doctor eagerly loads its reviews and more.
    create_all_sqlite_safe(engine, Base)
    made = []

    def make(user_id, **prefs):
        with SessionLocal() as db:
            _wipe(db, user_id)
            ensure_referenced_rows(db, user_id=user_id, role="doctor")
            db.add(Doctor(user_id=user_id))
            token = f"live-{user_id}"
            db.add(NotificationPreference(user_id=user_id, push_token=token, **prefs))
            db.commit()
        made.append(user_id)
        return token

    yield make
    with SessionLocal() as db:
        for user_id in made:
            _wipe(db, user_id)


@pytest.fixture
def sends(monkeypatch):
    """Every FCM send, with what the provider call could see of the database."""
    checked_out_before = engine.pool.checkedout()
    seen = []

    async def fcm(self, token, title, body, data=None):
        seen.append(
            {
                "token": token,
                "session_in_transaction": self.db is not None and self.db.in_transaction(),
                "connections_held": engine.pool.checkedout() - checked_out_before,
            }
        )
        return PushOutcome(True, "fcm")

    monkeypatch.setattr(NotificationService, "_send_fcm", fcm)
    return seen


def _quiet(token):
    return {"token": token, "session_in_transaction": False, "connections_held": 0}


async def test_the_tier2_flush_runs_no_sql_on_the_loop(doctor, sends):
    """Every five minutes. It read the queue, each recipient's preferences and
    committed on the loop, and send_notification's two commits ran there too."""
    from app.services.notification_jobs import tier2_coalesce_dispatcher_job

    token = doctor(_TIER2_DOCTOR)
    with SessionLocal() as db:
        for n in range(3):  # COALESCE_BATCH_THRESHOLD: flush now
            db.add(
                NotificationCoalesceQueue(
                    user_id=_TIER2_DOCTOR, event_type="doctor_message", title=f"t{n}", body="b"
                )
            )
        db.commit()

    with _sql_on_the_event_loop() as on_loop:
        await tier2_coalesce_dispatcher_job()

    assert on_loop == [], f"SQL on the event loop: {on_loop[:5]}"
    assert _quiet(token) in sends, sends
    with SessionLocal() as db:
        pending = db.query(NotificationCoalesceQueue).filter_by(
            user_id=_TIER2_DOCTOR, delivered_at=None
        )
        assert pending.count() == 0, "the flushed batch must be marked delivered"
        sent = db.query(Notification).filter_by(user_id=_TIER2_DOCTOR).one()
        assert (sent.notification_type, sent.delivery_state) == ("tier2_digest", "sent")


async def test_the_digest_runs_no_sql_on_the_loop(doctor, sends):
    """Three times a day, per doctor: preferences, zone, queue and the
    `doctor.user` lazy load all ran on the loop."""
    from app.services.notification_jobs import doctor_digest_morning_dispatcher_job
    from app.services.time_policy import user_zone

    with SessionLocal() as db:
        ensure_referenced_rows(db, user_id=_DIGEST_DOCTOR, role="doctor")
        db.commit()
        # Inside the ±30 min gate whenever the test runs.
        slot = datetime.now(timezone.utc).astimezone(user_zone(db, _DIGEST_DOCTOR)).time()
    token = doctor(_DIGEST_DOCTOR, digest_morning_time=slot.replace(microsecond=0))
    with SessionLocal() as db:
        db.add(
            NotificationDigestQueue(
                user_id=_DIGEST_DOCTOR, tier=3, event_type="documentation", title="t", body="b"
            )
        )
        db.commit()

    with _sql_on_the_event_loop() as on_loop:
        await doctor_digest_morning_dispatcher_job()

    assert on_loop == [], f"SQL on the event loop: {on_loop[:5]}"
    assert _quiet(token) in sends, sends
    with SessionLocal() as db:
        row = db.query(NotificationDigestQueue).filter_by(user_id=_DIGEST_DOCTOR).one()
        assert row.delivered_at is not None
        sent = db.query(Notification).filter_by(user_id=_DIGEST_DOCTOR).one()
        assert (sent.notification_type, sent.delivery_state) == ("digest_morning", "sent")


async def test_the_journal_feed_holds_no_connection_across_pubmed_or_the_llm(monkeypatch, tmp_path):
    """Weekly, and on demand from the cron route, all on the loop before. Two
    specialty groups on a database of their own: the first group's leader finds
    nothing, so the copy to its other member returns early after a read, and the
    second group's search follows. The group read, the preference read and that
    copy each left their transaction open across the next NCBI request (review
    Important 2); every request and the LLM call must see no connection held."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.models.doctor_journal_feed import DoctorJournalFeed
    from app.services import notification_jobs
    from app.services.rehab import pubmed_service
    from app.workers import education_news_worker
    from tests.unit.test_awaited_database_work_stays_off_the_event_loop import (
        _PMID,
        _NcbiReply,
        _one_recent_systematic_review,
    )

    private = create_engine(f"sqlite:///{tmp_path}/journal.db")
    create_all_sqlite_safe(private, Base)
    factory = sessionmaker(bind=private, autoflush=False, expire_on_commit=False)
    with factory() as db:
        for user_id, specialty in ((1, "cardiology"), (2, "cardiology"), (3, "neurology")):
            ensure_referenced_rows(db, user_id=user_id, role="doctor")
            # The ingestion skips doctors without a confirmed specialty
            # (backend-o4-myhub-specialty-scoping); these doctors are confirmed.
            db.add(Doctor(user_id=user_id, specialty=specialty, specialty_status="verified"))
        db.commit()
        neurologist = db.query(Doctor.id).filter_by(user_id=3).scalar()
    held = []

    async def ncbi(client, url, *, params):
        held.append((url.rsplit("/", 1)[-1], private.pool.checkedout()))
        if url.endswith("esearch.fcgi") and "neurology" not in params.get("term", "").lower():
            return _NcbiReply({"esearchresult": {"idlist": []}})  # cardiology finds nothing
        return await _one_recent_systematic_review(client, url, params=params)

    async def briefing(title, abstract, study_design, journal_name="", specialty=""):
        held.append(("llm", private.pool.checkedout()))
        return {"title_en": title, "summary_en": "Supervised exercise reduced pain."}

    monkeypatch.setattr(notification_jobs, "SessionLocal", factory)
    monkeypatch.setattr(pubmed_service, "_aget_with_retry", ncbi)
    monkeypatch.setattr(education_news_worker, "_generate_multilingual_bottom_lines", briefing)

    try:
        with _sql_on_the_event_loop() as on_loop:
            result = await notification_jobs.doctor_journal_feed_ingestion_job()
        with factory() as db:
            stored = db.query(DoctorJournalFeed.doctor_id, DoctorJournalFeed.source_pmid).all()
    finally:
        private.dispose()

    assert on_loop == [], f"SQL on the event loop: {on_loop[:5]}"
    calls = [call for call, _ in held]
    assert calls[-4:] == ["esearch.fcgi", "esummary.fcgi", "efetch.fcgi", "llm"], held
    assert set(calls[:-4]) == {"esearch.fcgi"}, "cardiology: searches (widened), no article"
    assert [connections for _, connections in held] == [0] * len(held), held
    assert (result["ingested"], stored) == (1, [(neurologist, _PMID)]), result


async def test_case_generation_holds_no_connection_across_any_llm_call(monkeypatch, tmp_path):
    """Sunday's weekly run (and the cron route): a case of the week, three
    puzzles and two dilemmas, on a database of its own. Each generator counted
    the week's items and saved each one on the loop; the count's transaction
    spanned the first item's LLM calls, and each save's refresh opened another
    that spanned the next item's (review Important 3)."""
    from types import SimpleNamespace

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.models.doctor_clinical_case import DoctorClinicalCase
    from app.services import clinical_case_generation_service as cases
    from app.services import notification_jobs

    private = create_engine(f"sqlite:///{tmp_path}/cases.db")
    create_all_sqlite_safe(private, Base)
    held = []

    class _Router:
        async def generate_subtask(self, prompt, max_tokens=0, system_instruction=None):
            held.append(("generate", private.pool.checkedout()))
            return SimpleNamespace(
                text='{"title": "An item", "difficulty": "intermediate", "content": {"stem": "s"}}'
            )

    async def translations(case):
        held.append(("translate", private.pool.checkedout()))

    factory = sessionmaker(bind=private, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(notification_jobs, "SessionLocal", factory)
    monkeypatch.setattr(cases, "get_llm_router", _Router)
    monkeypatch.setattr(cases, "_attach_translations", translations)

    try:
        with _sql_on_the_event_loop() as on_loop:
            result = await notification_jobs.doctor_clinical_case_generation_job(
                mode="weekly", specialty="cardiology"
            )
        with factory() as db:
            stored = sorted(t for (t,) in db.query(DoctorClinicalCase.case_type))
    finally:
        private.dispose()

    assert on_loop == [], f"SQL on the event loop: {on_loop[:5]}"
    assert len(held) == 12, "generate and translate for each of six items"
    assert [connections for _, connections in held] == [0] * 12, held
    assert (result["created"], result["errors"]) == (6, 0), result
    assert stored == ["case_of_week"] + ["diagnostic_puzzle"] * 3 + ["dilemma"] * 2


def _evidence_tables(bind) -> None:
    """guideline_chunks and evidence_retraction_log have PostgreSQL-only
    columns, so create_all_sqlite_safe skips them: plain-text stand-ins."""
    from sqlalchemy import inspect, text

    from app.models.evidence_retraction_log import EvidenceRetractionLog
    from app.models.guideline_chunk import GuidelineChunk

    with bind.begin() as conn:
        for table in (EvidenceRetractionLog.__table__, GuidelineChunk.__table__):
            if not inspect(conn).has_table(table.name):
                columns = ", ".join(f'"{column.name}" TEXT' for column in table.columns)
                conn.execute(text(f'CREATE TABLE "{table.name}" ({columns})'))


async def test_the_retraction_scan_holds_no_connection_across_ncbi(monkeypatch, tmp_path):
    """Weekly, Wednesdays 03:00 (re-review O1). The PMID extraction and the
    known-retraction lookup ran in hops that never ended their transaction, so
    the job's session sat idle in transaction across every NCBI batch: 50
    PMIDs each, behind the shared rate limiter, with a 30 s timeout."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.services import background_scheduler as bs
    from app.services import registry_index
    from app.services.rehab.retraction_watchdog import RetractionWatchdog
    from app.services.rehab import retraction_watchdog

    # Unit-only admission seam; this does not establish real service authority.
    monkeypatch.setattr(retraction_watchdog, "require_background_source_authority", lambda: None)

    private = create_engine(f"sqlite:///{tmp_path}/retraction.db")
    _evidence_tables(private)
    seen = []

    async def ncbi(self, pmids):
        seen.append((private.pool.checkedout(), self.db.in_transaction()))
        return {}

    monkeypatch.setattr(
        registry_index,
        "get_all_exercises",
        lambda: {"ex-1": {"exercise_id": "ex-1", "evidence_source": "PMID: 12345678"}},
    )
    monkeypatch.setattr(RetractionWatchdog, "_check_pubmed_retractions", ncbi)
    factory = sessionmaker(bind=private, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(bs, "SessionLocal", factory)

    try:
        with _sql_on_the_event_loop() as on_loop:
            await bs.retraction_watchdog_job()
    finally:
        private.dispose()

    assert on_loop == [], f"SQL on the event loop: {on_loop[:5]}"
    assert seen == [(0, False)], "(connections held, transaction open) at the NCBI step"


async def test_a_failed_notification_stage_ends_the_transaction_and_keeps_the_callers_edit(
    monkeypatch, tmp_path
):
    """Re-review O2. route_sync committed only when a channel was pending or
    nothing had failed, so a notify_async hop whose staging failed returned
    with the outer transaction open, and a job's session kept its connection
    until its next hop. The savepoint has already undone what failed; the
    commit keeps the caller's own edit, as the success path does (F2: a
    notification failure cannot erase a caller edit)."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.models.user import User
    from app.services.notification_router import UnifiedNotificationRouter, notify_async

    private = create_engine(f"sqlite:///{tmp_path}/route.db")
    create_all_sqlite_safe(private, Base)
    factory = sessionmaker(bind=private, autoflush=False, expire_on_commit=False)
    with factory() as db:
        ensure_referenced_rows(db, user_id=_ROUTED_DOCTOR, role="doctor")
        db.commit()

    def rejected(self, event, *, prepare_push):
        self.db.add(
            Notification(user_id=_ROUTED_DOCTOR, title="t", body="b", notification_type="general")
        )
        self.db.flush()
        return {
            "event_type": event.event_type,
            "channels_attempted": ["db_notification"],
            "channels_succeeded": [],
            "errors": ["db_notification: rejected"],
        }

    monkeypatch.setattr(UnifiedNotificationRouter, "_stage_event", rejected)
    try:
        with factory() as db:
            db.get(User, _ROUTED_DOCTOR).full_name = "Caller edit"
            result = await notify_async(
                db, "plan_pending_approval", doctor_user_id=_ROUTED_DOCTOR, title="t"
            )
            after_the_hop = (db.in_transaction(), private.pool.checkedout())
        with factory() as db:
            kept = db.get(User, _ROUTED_DOCTOR).full_name
            written = db.query(Notification).count()
    finally:
        private.dispose()

    assert result["errors"] == ["db_notification: rejected"], result
    assert after_the_hop == (False, 0), "(transaction open, connections held) after the hop"
    assert (kept, written) == ("Caller edit", 0)


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *_):
        return self

    order_by = limit = group_by = filter

    def all(self):
        return list(self._rows)

    def __iter__(self):
        return iter(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None

    def scalar(self):
        return self._rows[0] if self._rows else 0


class _InTurn(list):
    """One answer per successive query of the same model."""


class _ThreadRecordingSession:
    """Answers each query with the rows given for its model (`columns` for a
    query of columns or an aggregate), and records the kind and the thread of
    every query, commit, rollback and close. `kinds` shows each read hop ending
    its transaction: a "commit" before the job's next await."""

    def __init__(self, **rows_by_model):
        self.rows_by_model = rows_by_model
        self.calls: list[tuple[str, int]] = []

    def record(self, kind):
        self.calls.append((kind, threading.get_ident()))

    @property
    def kinds(self):
        return [kind for kind, _ in self.calls]

    @property
    def threads(self):
        return [thread for _, thread in self.calls]

    def query(self, model, *_):
        self.record("query")
        rows = self.rows_by_model.get(model.__name__ if isinstance(model, type) else "columns", [])
        return _Rows(rows.pop(0) if isinstance(rows, _InTurn) else rows)

    def commit(self):
        self.record("commit")

    def rollback(self):
        self.record("rollback")

    def close(self):
        self.record("close")

    def add_all(self, rows):
        self.record("add_all")
        self.added = list(rows)


class _Patient(SimpleNamespace):
    """Patient.full_name is a lazy load of its User in production: record it."""

    @property
    def full_name(self):
        self.session.record("name")
        return "Synthetic Patient"


@pytest.fixture
def notified(monkeypatch):
    """notify_async stages in the threadpool (P2-T15); what the jobs send."""
    from app.services import notification_contextual, notification_jobs, notification_router

    calls = []

    async def notify(db, event_type, **kwargs):
        calls.append((event_type, kwargs))
        return {"channels_succeeded": [], "errors": []}

    for module in (notification_jobs, notification_router, notification_contextual):
        monkeypatch.setattr(module, "notify_async", notify, raising=module is not notification_contextual)
    return calls


def _off_the_loop(db):
    return db.threads and threading.get_ident() not in db.threads


async def test_the_escalation_sweeper_reads_and_commits_off_the_loop(monkeypatch, notified):
    """Every five minutes: overdue alerts, the next clinician, the patient's
    name (a lazy load), and the commit."""
    from app.services import escalation_policy, notification_jobs

    now = datetime.now(timezone.utc)
    alert = SimpleNamespace(
        id=101,
        user_id=7,
        patient_id=3,
        notification_type="patient_emergency",
        escalation_deadline_at=now - timedelta(minutes=20),
        escalation_level=0,
        sent_at=now - timedelta(minutes=35),
        created_at=now - timedelta(minutes=35),
    )
    db = _ThreadRecordingSession(Notification=[alert])
    db.rows_by_model["Patient"] = [_Patient(id=3, session=db)]

    def next_recipient(session, *, patient_id, current_user_id):
        db.record("recipient")
        return 42

    monkeypatch.setattr(notification_jobs, "SessionLocal", lambda: db)
    monkeypatch.setattr(escalation_policy, "next_recipient", next_recipient)

    await notification_jobs.critical_escalation_sweeper_job()

    assert [(event, kw["doctor_user_id"]) for event, kw in notified] == [
        ("escalation_unacknowledged", 42)
    ]
    assert notified[0][1]["template_params"]["patient_name"] == "Synthetic Patient"
    assert (alert.escalated_to_user_id, alert.escalation_level) == (42, 1)
    assert db.kinds == "query commit recipient query name name commit commit close".split(), (
        "each hop must end its transaction"
    )
    assert _off_the_loop(db), "the sweeper used its session on the event loop"


async def test_the_teleconsult_reminder_reads_off_the_loop(monkeypatch, notified):
    """Every five minutes, twice: sessions, then each one's patient, doctor
    and names (a lazy load)."""
    from app.services import notification_jobs

    visit = SimpleNamespace(
        id=5,
        patient_id=3,
        doctor_id=8,
        session_code="P2T18",
        scheduled_at=datetime.now(timezone.utc) + timedelta(minutes=10),
    )
    db = _ThreadRecordingSession(
        TeleconsultSession=[visit], User=[SimpleNamespace(id=8, full_name="Dr. Synthetic")]
    )
    db.rows_by_model["Patient"] = [_Patient(id=3, user_id=9, session=db)]
    monkeypatch.setattr(notification_jobs, "SessionLocal", lambda: db)

    await notification_jobs.teleconsult_reminder_job()

    assert [event for event, _ in notified] == [
        "teleconsult_reminder_patient",
        "teleconsult_reminder_doctor",
    ]
    assert notified[1][1]["template_params"]["patient_name"] == "Synthetic Patient"
    assert db.kinds == "query commit query query name commit close".split(), (
        "each hop must end its transaction"
    )
    assert _off_the_loop(db), "the reminder used its session on the event loop"


async def test_the_mdt_reminder_reads_off_the_loop(monkeypatch, notified):
    """Every five minutes, three times: meetings, then each one's members."""
    from app.services import notification_jobs

    meeting = SimpleNamespace(
        id=1, team_id=2, meeting_date=datetime.now(timezone.utc) + timedelta(minutes=10)
    )
    db = _ThreadRecordingSession(MdtMeeting=[meeting], MdtMember=[SimpleNamespace(user_id=5)])
    monkeypatch.setattr(notification_jobs, "SessionLocal", lambda: db)

    await notification_jobs.mdt_meeting_starting_dispatcher_job()

    assert [(event, kw["doctor_user_id"]) for event, kw in notified] == [
        ("mdt_meeting_starting", 5)
    ]
    assert db.kinds == "query commit query commit close".split(), (
        "each hop must end its transaction"
    )
    assert _off_the_loop(db), "the reminder used its session on the event loop"


async def test_the_medication_reminder_reads_and_commits_off_the_loop(monkeypatch, notified):
    """Every five minutes: active meds, their patients, each slot's intake log,
    the day's dedup read, and the commit."""
    from app.services import medication_reminder_job as job
    from app.services import medication_schedule

    slot = datetime.now(job.LOCAL_TZ).strftime("%H:%M")  # due now
    med = SimpleNamespace(id=1, patient_id=3, drug_name="Aspirin", dose="100 mg")
    db = _ThreadRecordingSession(
        PatientMedication=[med], Patient=[SimpleNamespace(id=3, user_id=9)]
    )
    monkeypatch.setattr(job, "SessionLocal", lambda: db)
    monkeypatch.setattr(medication_schedule, "medication_slots_on", lambda med, day: [slot])

    await job.medication_reminder_job()

    assert [(event, kw["reference_type"]) for event, kw in notified] == [
        ("medication_reminder", f"medication_slot:{slot}")
    ]
    assert db.kinds == "query query query commit query commit commit close".split(), (
        "each hop must end its transaction"
    )
    assert _off_the_loop(db), "the reminder used its session on the event loop"


async def test_the_exercise_reminder_reads_and_commits_off_the_loop(monkeypatch, notified):
    """Every fifteen minutes: preferences, patients, then per patient the
    check-in guards, the unfinished count and each slot's guard."""
    from datetime import time

    from app.services import exercise_reminder_job as job

    pref = SimpleNamespace(
        user_id=9,
        checkin_reminder_time=time(0, 0),
        exercise_reminder_time_1=time(0, 0),
        exercise_reminder_time_2=None,
    )
    db = _ThreadRecordingSession(
        NotificationPreference=[pref], Patient=[SimpleNamespace(id=3, user_id=9)], columns=[2]
    )
    monkeypatch.setattr(job, "SessionLocal", lambda: db)

    await job.exercise_reminder_job()

    assert [event for event, _ in notified] == ["checkin_reminder", "task_reminder"]
    assert db.kinds == "query query commit query query query query commit commit close".split(), (
        "each hop must end its transaction"
    )
    assert _off_the_loop(db), "the reminder used its session on the event loop"


async def test_the_missed_dose_nudge_reads_and_commits_off_the_loop(monkeypatch, notified):
    """Every thirty minutes: meds, patients, users, intake logs, then each
    slot's patient and doctor dedup reads, and the commit."""
    from app.services import medication_schedule
    from app.services import missed_dose_notifier_job as job

    yesterday = datetime.now(job.LOCAL_TZ) - timedelta(days=1)  # the window has closed
    db = _ThreadRecordingSession(
        PatientMedication=[SimpleNamespace(id=1, patient_id=3, drug_name="Aspirin")],
        Patient=[SimpleNamespace(id=3, user_id=9)],
        User=[SimpleNamespace(id=9, full_name="Synthetic Patient")],
    )
    monkeypatch.setattr(job, "SessionLocal", lambda: db)
    monkeypatch.setattr(medication_schedule, "medication_slots_on", lambda med, day: ["08:00"])
    monkeypatch.setattr(medication_schedule, "slot_to_datetime", lambda slot, day: yesterday)

    await job.missed_dose_notifier_job()

    assert [event for event, _ in notified] == ["medication_missed", "patient_doses_missed"]
    assert (
        db.kinds == "query query query query commit query commit query commit commit close".split()
    ), "each hop must end its transaction"
    assert _off_the_loop(db), "the nudge used its session on the event loop"


async def test_the_end_of_day_exercise_summary_reads_and_commits_off_the_loop(
    monkeypatch, notified
):
    """Daily: unfinished counts, patients, users, each patient's dedup read."""
    from app.services import exercise_reminder_job as job

    db = _ThreadRecordingSession(
        columns=[(3, 2)],
        Patient=[SimpleNamespace(id=3, user_id=9)],
        User=[SimpleNamespace(id=9, full_name="Synthetic Patient")],
    )
    monkeypatch.setattr(job, "SessionLocal", lambda: db)

    await job.exercise_missed_doctor_job()

    assert [event for event, _ in notified] == ["patient_exercises_missed"]
    assert db.kinds == "query query query commit query commit commit close".split(), (
        "each hop must end its transaction"
    )
    assert _off_the_loop(db), "the summary used its session on the event loop"


async def test_the_daily_task_reminder_reads_off_the_loop(monkeypatch, notified):
    from app.services import notification_jobs

    db = _ThreadRecordingSession(columns=[(3, 2)], Patient=[SimpleNamespace(id=3, user_id=9)])
    monkeypatch.setattr(notification_jobs, "SessionLocal", lambda: db)

    await notification_jobs.daily_task_reminder_job()

    assert [(event, kw["template_params"]) for event, kw in notified] == [
        ("task_reminder", {"count": 2})
    ]
    assert db.kinds == "query query commit close".split(), "each hop must end its transaction"
    assert _off_the_loop(db), "the reminder used its session on the event loop"


async def test_the_adherence_nudge_reads_off_the_loop(monkeypatch, notified):
    from app.services import notification_jobs

    # Patient 3 had tasks yesterday, completed none of them, holds an active plan.
    db = _ThreadRecordingSession(
        columns=_InTurn([[(3,)], [], [(3,)]]), Patient=[SimpleNamespace(id=3, user_id=9)]
    )
    monkeypatch.setattr(notification_jobs, "SessionLocal", lambda: db)

    await notification_jobs.adherence_nudge_job()

    assert [event for event, _ in notified] == ["adherence_nudge"]
    assert db.kinds == "query query query query commit close".split(), (
        "each hop must end its transaction"
    )
    assert _off_the_loop(db), "the nudge used its session on the event loop"


async def test_the_documentation_check_reads_off_the_loop(monkeypatch, notified):
    from app.services import notification_jobs

    plan = SimpleNamespace(id=5, patient_id=3, is_approved=False)
    db = _ThreadRecordingSession(RehabPlan=[plan])
    monkeypatch.setattr(notification_jobs, "SessionLocal", lambda: db)

    await notification_jobs.documentation_check_job()

    assert [event for event, _ in notified] == ["documentation_incomplete"]
    assert db.kinds == "query commit query commit close".split(), (
        "each hop must end its transaction"
    )
    assert _off_the_loop(db), "the check used its session on the event loop"


async def test_the_adherence_critical_detector_reads_off_the_loop(monkeypatch, notified):
    """Daily: assignments, then per patient the missed tasks, patient and user."""
    from app.services import notification_jobs

    db = _ThreadRecordingSession(
        DoctorPatient=[SimpleNamespace(id=1, patient_id=3, doctor_id=8)],
        DailyTask=[object(), object(), object()],
        Patient=[SimpleNamespace(id=3, user_id=9)],
        User=[SimpleNamespace(id=9, full_name="Synthetic Patient")],
    )
    monkeypatch.setattr(notification_jobs, "SessionLocal", lambda: db)

    await notification_jobs.adherence_critical_detector_job()

    assert [(event, kw["template_params"]["patient_name"]) for event, kw in notified] == [
        ("adherence_summary", "Synthetic Patient")
    ]
    assert db.kinds == "query commit query query query commit close".split(), (
        "each hop must end its transaction"
    )
    assert _off_the_loop(db), "the detector used its session on the event loop"


@pytest.mark.parametrize("slot", ["midday", "evening"])
async def test_the_education_card_delivery_reads_off_the_loop(monkeypatch, notified, slot):
    """Daily at 13:00 and 19:00: plans, then per plan the patient, the last
    education push and the oldest unread card."""
    from app.services import notification_jobs

    from app.services import patient_education_authority
    monkeypatch.setattr(patient_education_authority, "card_is_authorized", lambda db, card: True)
    card = SimpleNamespace(id=123, title_en="Walk daily", content_en="Short walks help.")
    db = _ThreadRecordingSession(
        RehabPlan=[SimpleNamespace(patient_id=3)],
        Patient=[SimpleNamespace(id=3, user_id=9, primary_language="en")],
        PatientEducationCard=[card],
    )
    monkeypatch.setattr(notification_jobs, "SessionLocal", lambda: db)

    await getattr(notification_jobs, f"patient_education_{slot}_delivery_job")()

    assert [(event, kw["title"]) for event, kw in notified] == [("education_micro", "Walk daily")]
    assert db.kinds == "query commit query query query commit close".split(), (
        "each hop must end its transaction"
    )
    assert _off_the_loop(db), "the delivery used its session on the event loop"


class _EBContent(SimpleNamespace):
    def get_title(self, language):
        return self.title

    def get_body(self, language):
        return self.body


@pytest.mark.parametrize(
    "job, diagnosis, event",
    [
        ("education_micro_learning_job", "knee osteoarthritis", "education_micro"),
        ("fear_reassurance_job", "chronic pain", "fear_reassurance"),
    ],
)
async def test_the_eb_content_pushes_read_off_the_loop(
    monkeypatch, notified, job, diagnosis, event
):
    """Daily at 08:00 and 09:00: plans and patients, then per plan the
    evidence-based content and the day's dedup read."""
    from app.services import notification_jobs

    db = _ThreadRecordingSession(
        RehabPlan=[SimpleNamespace(patient_id=3, plan_text=diagnosis, diagnosis_text="")],
        Patient=[SimpleNamespace(id=3, user_id=9, primary_language="en")],
        EBContent=[_EBContent(title="Movement is safe", body="Pain is not damage.")],
    )
    monkeypatch.setattr(notification_jobs, "SessionLocal", lambda: db)

    await getattr(notification_jobs, job)()

    assert notified == [], "Unreviewed static clinical advice must not be dispatched"
    assert db.kinds == [], "Withheld advice should not access patient records"



async def test_eb_ingestion_dedupes_and_commits_off_the_loop(monkeypatch):
    """Weekly. Each query's dedupe reads and the specialty's one commit ran on
    the loop, and the reads' transaction stayed open across every later PubMed
    search. EBIngestionService is exempt as a constructor in the ratchet on
    the strength of this test."""
    # Unit-only admission seam; this tests dormant dedupe/transaction behavior,
    # not an authorized live service context (covered by the negative below).
    monkeypatch.setattr("app.features.plan_generation.infrastructure.retrieval_permissions.require_background_source_authority", lambda: None)
    from app.services import eb_ingestion_service as eb
    from app.services import notification_jobs
    from app.services.rehab import pubmed_service

    trial = SimpleNamespace(pmid="12345678", title="A randomized trial", abstract="a")

    async def search(self, **kwargs):
        return [trial], SimpleNamespace()

    db = _ThreadRecordingSession()  # the store holds no row for the PMID yet
    monkeypatch.setattr(pubmed_service.PubMedService, "search", search)
    monkeypatch.setattr(eb, "SPECIALTY_QUERIES", {"cardiology": [{"condition": "cardiac rehab"}]})
    monkeypatch.setattr(notification_jobs, "SessionLocal", lambda: db)

    await notification_jobs.eb_evidence_ingestion_job()

    assert _off_the_loop(db), "the ingestion used its session on the event loop"
    assert db.kinds == "query commit add_all commit close".split(), (
        "each hop must end its transaction"
    )
    assert [row.pmid for row in db.added] == ["12345678"]


async def test_the_smart_contextual_tip_reads_off_the_loop(monkeypatch, notified):
    from app.services import notification_contextual as job

    db = _ThreadRecordingSession(
        RehabPlan=[SimpleNamespace(patient_id=3)], Patient=[SimpleNamespace(id=3, user_id=9)]
    )
    monkeypatch.setattr(job, "SessionLocal", lambda: db, raising=False)

    await job.smart_contextual_notification_job()

    assert notified == [], "Season/calendar must not prescribe clinical advice"
    assert db.kinds == [], "Withheld advice should not access patient records"



async def test_the_missing_vitals_detector_reads_off_the_loop(monkeypatch, notified):
    """Daily: assignments, then per patient the plan, today's readings, the
    day's alert, the patient and the user."""
    from app.services import missing_vitals_detector as job

    db = _ThreadRecordingSession(
        DoctorPatient=[SimpleNamespace(id=1, patient_id=3, doctor_id=8)],
        columns=_InTurn([[(7,)], [], []]),  # an active plan, no reading, no alert
        Patient=[SimpleNamespace(id=3, user_id=9)],
        User=[SimpleNamespace(id=9, full_name="Synthetic Patient")],
    )
    monkeypatch.setattr(job, "SessionLocal", lambda: db)

    await job.missing_vitals_detector_job()

    assert [(e, kw["template_params"]["patient_name"]) for e, kw in notified] == [
        ("vitals_missing", "Synthetic Patient")
    ]
    assert db.kinds == "query commit query query query query query commit close".split(), (
        "each hop must end its transaction"
    )
    assert _off_the_loop(db), "the detector used its session on the event loop"


async def test_the_plan_expiration_reminder_reads_and_commits_off_the_loop(monkeypatch, notified):
    """Daily: the expiring and the expired plans, each patient's name, commit."""
    from app.services import notification_jobs

    now = datetime.now(timezone.utc)
    expiring = SimpleNamespace(
        patient_id=3, expires_at=now + timedelta(days=3), reminder_sent_at=None
    )
    expired = SimpleNamespace(patient_id=3, expires_at=now - timedelta(days=1))
    db = _ThreadRecordingSession(
        PlanExpiration=_InTurn([[expiring], [expired]]),
        Patient=[SimpleNamespace(id=3, user_id=9)],
        User=[SimpleNamespace(id=9, full_name="Synthetic Patient")],
    )
    monkeypatch.setattr(notification_jobs, "SessionLocal", lambda: db)

    await notification_jobs.plan_expiration_reminder_job()

    assert [event for event, _ in notified] == [
        "plan_expiring",
        "follow_up_reminder",
        "follow_up_reminder",
    ]
    assert expiring.reminder_sent_at is not None
    assert expired.expired_notification_sent is True
    assert (
        db.kinds
        == "query commit query query commit query commit query query commit commit close".split()
    ), "each hop must end its transaction"
    assert _off_the_loop(db), "the reminder used its session on the event loop"


async def test_the_tomorrow_preview_reads_and_commits_off_the_loop(monkeypatch, notified):
    """Hourly: patients, then each one's zone, tomorrow's tasks and
    appointments, and the commit."""
    from app.services import notification_jobs, time_policy

    now = datetime.now(timezone.utc)
    evening = timezone(timedelta(hours=(20 - now.hour + 12) % 24 - 12))  # 20:xx local now
    db = _ThreadRecordingSession(
        Patient=[SimpleNamespace(id=3, user_id=9)],
        DailyTask=[SimpleNamespace(precautions="No overhead lifting")],
    )

    def zone(session, user_id):
        db.record("zone")
        return evening

    monkeypatch.setattr(notification_jobs, "SessionLocal", lambda: db)
    monkeypatch.setattr(time_policy, "user_zone", zone)

    await notification_jobs.patient_tomorrow_preview_job()

    assert [(event, kw["template_params"]) for event, kw in notified] == [
        ("tomorrow_preview", {"task_count": 1, "note": "No overhead lifting"})
    ]
    assert db.kinds == "query commit zone query query commit commit close".split(), (
        "each hop must end its transaction"
    )
    assert _off_the_loop(db), "the preview used its session on the event loop"


# The retention jobs bind a datetime into raw SQL; on SQLite that goes through
# sqlite3's default adapter, deprecated in Python 3.12 (production is PostgreSQL).
@pytest.mark.filterwarnings("ignore:The default datetime adapter is deprecated:DeprecationWarning")
async def test_a_job_that_is_only_database_work_runs_in_a_thread():
    """Such jobs are plain defs wrapped by off_the_loop: the scheduler and
    their callers still await them, and their SQL runs in a worker thread.
    These four only read or prune, so they are safe on the shared database."""
    from app.services import background_scheduler as bs

    create_all_sqlite_safe(engine, Base)
    with _sql_on_the_event_loop() as on_loop:
        for job in (
            bs.weekly_analytics_job,
            bs.chain_verification_job,
            bs.scheduler_run_retention_job,
            bs.user_session_retention_job,
        ):
            await job()

    assert on_loop == [], f"SQL on the event loop: {on_loop[:5]}"


@pytest.fixture
def education_patient():
    """An active patient; its education cards are removed afterwards."""
    from app.models.patient import Patient
    from app.models.patient_education_card import PatientEducationCard

    create_all_sqlite_safe(engine, Base)
    with SessionLocal() as db:
        ensure_referenced_rows(db, clinic_id=1, user_id=_EDUCATION_PATIENT_USER)
        patient = Patient(user_id=_EDUCATION_PATIENT_USER, clinic_id=1, enrollment_status="active")
        db.add(patient)
        db.commit()
        patient_id = patient.id
    yield patient_id
    with SessionLocal() as db:
        db.query(PatientEducationCard).filter_by(patient_id=patient_id).delete()
        db.query(Patient).filter_by(id=patient_id).delete()
        db.commit()


async def test_the_education_slot_job_runs_no_sql_on_the_loop(education_patient):
    """Three times a day, for every active patient: the patient read and the
    context build (a dozen queries) ran on the loop. With no retrieved
    evidence, production's case, each patient's cards are withheld."""
    from app.services.background_scheduler import patient_education_slot_job

    with _sql_on_the_event_loop() as on_loop:
        await patient_education_slot_job("morning")

    assert on_loop == [], f"SQL on the event loop: {on_loop[:5]}"


async def test_education_cards_hold_no_transaction_across_the_llm(monkeypatch, education_patient):
    """When evidence is retrieved, the context read ends before the LLM call."""
    import app.services.patient_education_generator as gen

    checked_out_before = engine.pool.checkedout()
    held_during_llm = []

    class _Router:
        async def generate_subtask(self, prompt, **kwargs):
            held_during_llm.append(engine.pool.checkedout() - checked_out_before)
            return SimpleNamespace(text='{"cards": []}')

    monkeypatch.setattr(gen, "guidelines_for", lambda *a, **k: ["NICE NG226 (2022)"])
    monkeypatch.setattr(gen, "get_llm_router", _Router)

    with SessionLocal() as db, _sql_on_the_event_loop() as on_loop:
        with pytest.raises(ValueError, match="non-empty cards"):
            await gen.generate_cards_for_patient(db, education_patient, slot="morning", count=1)

    assert on_loop == [], f"SQL on the event loop: {on_loop[:5]}"
    assert held_during_llm == [0], "a connection was held across the LLM call"


async def test_board_prep_reads_and_saves_off_the_loop_and_holds_nothing_across_the_llm(
    doctor, monkeypatch
):
    """Twice a day for every verified doctor: the doctor and study-stats reads,
    the LLM call inside their transaction, and the save, all on the loop."""
    import json

    from app.models.doctor_board_question import DoctorBoardQuestion
    from app.services import board_prep_generation_service as prep

    doctor(_BOARD_PREP_DOCTOR)
    with SessionLocal() as db:
        doctor_id = db.query(Doctor.id).filter_by(user_id=_BOARD_PREP_DOCTOR).scalar()
    checked_out_before = engine.pool.checkedout()
    held_during_llm = []
    question = {
        "stem_en": "Which test?",
        "options_en": [{"letter": "A", "text": "ECG"}],
        "correct_answer": "A",
        "domain": "cardiology",
    }

    class _Router:
        async def generate_subtask(self, prompt, max_tokens=0, system_instruction=None):
            held_during_llm.append(engine.pool.checkedout() - checked_out_before)
            return SimpleNamespace(text=json.dumps([question]))

    monkeypatch.setattr(prep, "get_llm_router", _Router)

    try:
        with SessionLocal() as db, _sql_on_the_event_loop() as on_loop:
            questions = await prep.BoardPrepGenerationService().generate_session(
                db, doctor_id, "morning_session"
            )

        assert on_loop == [], f"SQL on the event loop: {on_loop[:5]}"
        assert held_during_llm == [0], "a connection was held across the LLM call"
        assert len(questions) == 1
        with SessionLocal() as db:
            assert db.query(DoctorBoardQuestion).filter_by(doctor_id=doctor_id).count() == 1
    finally:
        with SessionLocal() as db:
            db.query(DoctorBoardQuestion).filter_by(doctor_id=doctor_id).delete()
            db.commit()


async def test_the_board_prep_job_reads_its_doctors_off_the_loop(monkeypatch):
    from app.services import board_prep_generation_service as prep
    from app.services import notification_jobs

    db = _ThreadRecordingSession(columns=[(11,), (12,)])
    generated_for = []

    async def generate_session(self, session, doctor_id, session_type):
        generated_for.append(doctor_id)
        return []

    monkeypatch.setattr(notification_jobs, "SessionLocal", lambda: db)
    monkeypatch.setattr(prep, "get_llm_router", lambda: None)
    monkeypatch.setattr(prep.BoardPrepGenerationService, "generate_session", generate_session)

    await notification_jobs.doctor_board_prep_generation_job("morning_session")

    assert generated_for == [11, 12]
    assert db.kinds == "query commit close".split(), "each hop must end its transaction"
    assert _off_the_loop(db), "the job used its session on the event loop"


async def test_the_run_ledger_is_written_off_the_loop():
    """APScheduler dispatches every job's completion on the event loop, and its
    listener wrote the ledger row there: a pool checkout and a commit after
    every run, about 150 an hour."""
    from apscheduler.events import EVENT_JOB_EXECUTED

    from app.models.scheduler_job_run import SchedulerJobRun
    from app.services import background_scheduler as bs

    create_all_sqlite_safe(engine, Base)
    job_id = "p2t18_ledger"
    executed = SimpleNamespace(
        code=EVENT_JOB_EXECUTED,
        job_id=job_id,
        scheduled_run_time=datetime.now(timezone.utc),
        exception=None,
    )

    try:
        with _sql_on_the_event_loop() as on_loop:
            written = bs._on_job_event(executed)
            if written is not None:
                await asyncio.wrap_future(written)

        assert on_loop == [], f"SQL on the event loop: {on_loop[:5]}"
        with SessionLocal() as db:
            assert db.query(SchedulerJobRun).filter_by(job_id=job_id).count() == 1
    finally:
        with SessionLocal() as db:
            db.query(SchedulerJobRun).filter_by(job_id=job_id).delete()
            db.commit()


async def test_a_run_skipped_because_the_last_one_is_still_going_is_in_the_ledger():
    """Re-review N1. On two threads a long whole-job holder can make a job
    overrun its next fire time. APScheduler then skips that run (every job here
    has max_instances=1) and said so only in a WARNING line, never in the
    ledger, where an operator looks for a job that stopped running."""
    from apscheduler.events import EVENT_JOB_MAX_INSTANCES
    from apscheduler.schedulers.asyncio import AsyncIOScheduler

    from app.models.scheduler_job_run import SchedulerJobRun
    from app.services import background_scheduler as bs

    create_all_sqlite_safe(engine, Base)
    job_id = "p2t18_still_running"
    release, skipped, writes = asyncio.Event(), asyncio.Event(), []

    async def still_running():
        await release.wait()

    def ledger(event):
        writes.append(bs._on_job_event(event))

    sched = AsyncIOScheduler()
    sched.add_listener(ledger, bs._LEDGER_EVENTS)
    sched.add_listener(lambda _: skipped.set(), EVENT_JOB_MAX_INSTANCES)
    sched.add_job(
        still_running,
        "interval",
        seconds=0.1,
        id=job_id,
        next_run_time=datetime.now(timezone.utc),
    )
    sched.start()
    try:
        await asyncio.wait_for(skipped.wait(), timeout=5)
    finally:
        release.set()
        sched.shutdown(wait=False)
    try:
        for write in writes:
            if write is not None:
                await asyncio.wrap_future(write)
        with SessionLocal() as db:
            statuses = {s for (s,) in db.query(SchedulerJobRun.status).filter_by(job_id=job_id)}
    finally:
        with SessionLocal() as db:
            db.query(SchedulerJobRun).filter_by(job_id=job_id).delete()
            db.commit()

    assert "skipped" in statuses, statuses


async def test_the_five_minute_tick_fits_the_scheduler_threads_connections(
    monkeypatch, tmp_path, caplog
):
    """Every five minutes nine jobs start in one wakeup. If a hop left its
    transaction open, each job's session would keep a connection until its
    next hop, queued behind every other job's first hop: the scheduler would
    hold one connection per job, not per thread, and with fewer connections
    than jobs every thread would wait out pool_timeout (review Critical 1).
    Each hop ends its transaction inside the hop, so the scheduler's threads
    bound its connections. The pool is 20+0, so the peak is the threads'
    bound, not the pool's (re-review N2)."""
    import logging

    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import QueuePool

    from app.core.db_thread import SCHEDULER_DB_EXECUTOR, SCHEDULER_DB_THREADS
    from app.services import medication_reminder_job, notification_jobs

    small = create_engine(
        f"sqlite:///{tmp_path}/tick.db",
        poolclass=QueuePool,
        pool_size=20,
        max_overflow=0,
        pool_timeout=1,
    )
    create_all_sqlite_safe(small, Base)
    held, peak, checkouts = [0], [0], [0]
    lock = threading.Lock()

    def checkout(*_):
        with lock:
            held[0] += 1
            checkouts[0] += 1
            peak[0] = max(peak[0], held[0])

    def checkin(*_):
        with lock:
            held[0] -= 1

    event.listen(small, "checkout", checkout)
    event.listen(small, "checkin", checkin)
    factory = sessionmaker(bind=small, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(notification_jobs, "SessionLocal", factory)
    monkeypatch.setattr(medication_reminder_job, "SessionLocal", factory)
    tick = [
        notification_jobs.tier2_coalesce_dispatcher_job,
        notification_jobs.critical_escalation_sweeper_job,
        notification_jobs.mdt_meeting_starting_dispatcher_job,
        notification_jobs.mdt_meeting_60min_reminder_job,
        notification_jobs.mdt_meeting_24h_reminder_job,
        notification_jobs.teleconsult_reminder_job,
        notification_jobs.teleconsult_60min_reminder_job,
        notification_jobs.push_retry_sweeper_job,
        medication_reminder_job.medication_reminder_job,
    ]

    token = hop_executor.set(SCHEDULER_DB_EXECUTOR)  # as start_on_scheduler_threads does
    try:
        with caplog.at_level(logging.WARNING):
            await asyncio.gather(*(job() for job in tick))
    finally:
        hop_executor.reset(token)
        small.dispose()

    timeouts = [r.getMessage()[:90] for r in caplog.records if "QueuePool limit" in r.getMessage()]
    assert timeouts == [], timeouts
    assert checkouts[0] >= len(tick), "every job must have reached the database"
    assert peak[0] <= SCHEDULER_DB_THREADS, f"{peak[0]} connections held at once"


async def test_work_on_the_scheduler_threads_runs_in_a_copied_context(monkeypatch):
    """Review M4. The ledger write and the four `_executor` jobs ran in each
    worker thread's own context, not a copy of the caller's, so a ContextVar
    one of them set and never reset (RLS scope lives in ContextVars) was seen
    by the next work on that thread."""
    import time

    from app.core.db_thread import SCHEDULER_DB_EXECUTOR
    from app.db import rls_session as rls
    from app.services import audit_chain
    from app.services import background_scheduler as bs

    def leaky(db, batch_limit, spec):  # sets the scope and never resets it
        rls.set_current_clinic(777)
        time.sleep(0.05)  # keep both threads busy, so both run one
        return {}

    ledger_saw = []
    monkeypatch.setattr(audit_chain, "chain_pending_rows", leaky)
    monkeypatch.setattr(bs, "SessionLocal", lambda: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(
        bs, "_record_job_run", lambda *a: ledger_saw.append(rls.get_current_clinic())
    )

    await asyncio.gather(*(bs.ai_audit_chain_job() for _ in range(4)))
    writes = [
        bs._record_job_run_off_the_loop("executed", "x", None, None, 1, None) for _ in range(4)
    ]
    await asyncio.gather(*(asyncio.wrap_future(write) for write in writes))
    threads_hold = [SCHEDULER_DB_EXECUTOR.submit(rls.get_current_clinic) for _ in range(4)]

    assert ledger_saw == [None] * 4, "a ledger write saw another job's scope"
    assert [f.result(timeout=5) for f in threads_hold] == [None] * 4, "a job's scope stayed"


async def test_a_started_scheduler_runs_its_jobs_database_hops_on_its_own_threads():
    """Not on the loop's default executor, which request hops, job heartbeats
    and the dispatcher poll share; and without changing the caller's context."""
    from apscheduler.schedulers.asyncio import AsyncIOScheduler

    from app.services.background_scheduler import start_on_scheduler_threads

    ran_on = asyncio.get_running_loop().create_future()

    async def job():
        ran_on.set_result(await db_in_thread(lambda: threading.current_thread().name))

    sched = AsyncIOScheduler()
    sched.add_job(job, "date", run_date=datetime.now(timezone.utc) + timedelta(milliseconds=50))
    start_on_scheduler_threads(sched)
    try:
        thread_name = await asyncio.wait_for(ran_on, timeout=5)
    finally:
        sched.shutdown(wait=False)

    assert thread_name.startswith("scheduler-db"), thread_name
    assert hop_executor.get() is None
    default_thread = await db_in_thread(lambda: threading.current_thread().name)
    assert not default_thread.startswith("scheduler-db"), default_thread


async def test_unsupported_eb_ingestion_neither_dispatches_nor_touches_patient_sql(monkeypatch):
    """No service authority exists; close the scheduler session off the loop."""
    from app.services import eb_ingestion_service as eb
    from app.services import notification_jobs
    from app.services.rehab import pubmed_service
    calls = []
    async def search(self, **kwargs):
        calls.append("provider")
        return [], SimpleNamespace()
    db = _ThreadRecordingSession()
    monkeypatch.setattr(pubmed_service.PubMedService, "search", search)
    monkeypatch.setattr(eb, "SPECIALTY_QUERIES", {"cardiology": [{"condition": "synthetic"}]})
    monkeypatch.setattr(notification_jobs, "SessionLocal", lambda: db)
    result = await eb.EBIngestionService(db).ingest_all_specialties()
    assert result["cardiology"]["status"] == "blocked_permission"
    assert result["cardiology"]["code"] == "SOURCE_PERMISSION_REQUIRED"
    await notification_jobs.eb_evidence_ingestion_job()
    assert calls == [] and getattr(db, "added", []) == []
    assert db.kinds == ["close"]
    assert _off_the_loop(db), "The session must still close off the event loop"
