"""The scheduler's database work has a small pool of its own (P2-T18 follow-up).

The leader process ran the scheduler's hops, up to two executor threads, and
the leader lock out of the same pool its web requests use. At production's
per-process total of 3 that left the leader nothing for requests, and a busy
request load left the five-minute tick waiting out pool_timeout. A session
opened in the scheduler's context (the hop_executor ContextVar that
start_on_scheduler_threads sets) binds to the scheduler's engine; every other
session keeps the web pool. The fleet budget reserves that pool once.
"""

from __future__ import annotations

import ast
import asyncio
import contextvars
import logging
import threading
import time
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import Pool, QueuePool

from app.core.db_thread import (
    SCHEDULER_DB_EXECUTOR,
    SCHEDULER_DB_THREADS,
    db_in_thread,
    db_in_thread_released,
    hop_executor,
)
from app.db import database
from app.db.database import Base, SessionLocal
from tests.conftest_sqlite_helper import create_all_sqlite_safe
from tests.fixture_schema import create_tables


def _in_scheduler_context(fn, *args):
    """Run ``fn`` in the context start_on_scheduler_threads gives every job."""
    context = contextvars.copy_context()
    context.run(hop_executor.set, SCHEDULER_DB_EXECUTOR)
    return context.run(fn, *args)


@pytest.fixture
def fresh_scheduler_pool(monkeypatch):
    """No scheduler engine yet, as in a process that has not started one; the
    one a test creates is closed afterwards."""
    monkeypatch.setattr(database, "_scheduler_engine", None, raising=False)
    yield
    if database._scheduler_engine is not None:
        database._scheduler_engine.dispose()


def test_scheduler_sessions_bind_to_the_scheduler_pool_and_web_sessions_do_not(
    fresh_scheduler_pool,
):
    web = SessionLocal()
    assert web.get_bind() is database.app_engine
    assert database._scheduler_engine is None, "a web session must not create the pool"

    scheduled = _in_scheduler_context(lambda: SessionLocal().get_bind())
    pool = database.scheduler_engine().pool
    assert scheduled is database.scheduler_engine()
    assert scheduled is not database.app_engine
    # One connection per scheduler thread, plus the leader lock and the audit
    # chainer's lock; never more.
    assert (pool.size(), pool._max_overflow) == (SCHEDULER_DB_THREADS + 2, 0)
    assert SCHEDULER_DB_EXECUTOR._max_workers == SCHEDULER_DB_THREADS

    # A session bound explicitly keeps its bind, in the scheduler's context too.
    with database.engine.connect() as connection:
        explicit = _in_scheduler_context(lambda: SessionLocal(bind=connection).get_bind())
        assert explicit is connection
    web.close()


async def test_a_job_s_hop_takes_its_connection_from_the_scheduler_pool(fresh_scheduler_pool):
    async def hop():
        db = SessionLocal()
        try:
            return await db_in_thread_released(
                db, lambda: (db.connection().engine, database.scheduler_engine().pool.checkedout())
            )
        finally:
            await db_in_thread(db.close)

    web_before = database.app_engine.pool.checkedout()
    context = contextvars.copy_context()
    context.run(hop_executor.set, SCHEDULER_DB_EXECUTOR)
    bind, held = await asyncio.get_running_loop().create_task(hop(), context=context)

    assert (bind, held) == (database.scheduler_engine(), 1)
    assert database.scheduler_engine().pool.checkedout() == 0, "the hop returned its connection"
    assert database.app_engine.pool.checkedout() == web_before


@pytest.fixture
def recorded_set_locals(monkeypatch, fresh_scheduler_pool):
    """The RLS after_begin listener is installed on SessionLocal, not on an
    engine, and acts on PostgreSQL only: both SQLite dialects claim to be it,
    and the SET LOCAL statements it issues are recorded, with their engine,
    instead of run."""
    from sqlalchemy.engine import Connection

    recorded = []
    run = Connection.exec_driver_sql

    def record(connection, statement, *args, **kwargs):
        if statement.startswith("SET LOCAL"):
            recorded.append((connection.engine, statement))
            return None
        return run(connection, statement, *args, **kwargs)

    monkeypatch.setattr(Connection, "exec_driver_sql", record)
    for bind in (database.app_engine, database.scheduler_engine()):
        monkeypatch.setattr(bind.dialect, "name", "postgresql")
    assert getattr(SessionLocal, "_rls_listener_installed", False)
    return recorded


def _one_transaction(clinic=None, user=None, web=False):
    """One session transaction under the given scope, in a context of its own."""
    from app.db import rls_session as rls

    def run():
        rls.set_current_clinic(clinic)
        rls.set_current_user(user)
        rls.set_web_scope(web)
        rls.set_bypass_rls(False)
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))

    contextvars.copy_context().run(run)


def test_the_rls_listener_sets_the_tenant_on_scheduler_sessions_as_on_web_ones(
    recorded_set_locals,
):
    """It must fire for a scheduler-pool connection exactly as for a web one."""
    from app.db import rls_session as rls

    _one_transaction(clinic=5, user=7)
    _in_scheduler_context(_one_transaction, 5, 7)

    expected = ["SET LOCAL app.clinic_id = 5", f"SET LOCAL {rls.RLS_USER_SETTING} = 7"]
    assert recorded_set_locals == [(database.app_engine, s) for s in expected] + [
        (database.scheduler_engine(), s) for s in expected
    ]


def test_strict_rls_bypasses_scheduler_sessions_and_fails_web_ones_closed(
    monkeypatch, recorded_set_locals
):
    """Review Minor 9, probe D's shape. Under the strict policy a session with
    no clinic must say what it is. A system session, which a scheduled job's
    is, sets the bypass, on the scheduler's engine. A web-scoped one sets
    nothing, so the policy denies, in the scheduler's context too."""
    from app.db import rls_session as rls

    monkeypatch.setattr(rls, "_strict_enabled", lambda: True)
    scheduler, web = database.scheduler_engine(), database.app_engine
    bypass = f"SET LOCAL {rls.RLS_BYPASS_SETTING} = 'on'"
    cases = {
        "a scheduled job's session": (
            lambda: _in_scheduler_context(_one_transaction),
            [(scheduler, bypass)],
        ),
        "a lifespan session": (_one_transaction, [(web, bypass)]),
        "a web session with no clinic": (lambda: _one_transaction(web=True), []),
        "a web-scoped session in the scheduler's context": (
            lambda: _in_scheduler_context(lambda: _one_transaction(web=True)),
            [],
        ),
        "a scheduled job's session with a clinic": (
            lambda: _in_scheduler_context(_one_transaction, 9),
            [(scheduler, "SET LOCAL app.clinic_id = 9")],
        ),
    }
    for name, (run_case, expected) in cases.items():
        recorded_set_locals.clear()
        run_case()
        assert recorded_set_locals == expected, name


@pytest.fixture
def fake_advisory_lock():
    """SQLite has no advisory locks: new connections get a stand-in that
    answers what the test sets. 0 is another process holding the lock; None
    is a lock query that fails.

    Listening on the process-global ``Pool`` class used to install the stub
    on every engine's connections, not just the scheduler's under test: any
    other pool (the web engine, a fresh scheduler pool in another test) that
    opened a new physical connection while this fixture was active got the
    same ``create_function`` call, which a real (Postgres) connection has no
    such method for. Scope it to the one engine this test actually exercises.

    A real Postgres-backed scheduler engine already has genuine
    pg_try_advisory_lock/pg_advisory_unlock, so granted=1 (the common case)
    just lets those run for real — nothing else holds a fresh lock id. There
    is no driver-level stub to install for 0/None, so those fail the new
    connection outright instead: every caller here only ever checks that
    _take_leader_lock() came back None, never why.
    """
    answer = {"granted": 1}

    def lock(_lock_id):
        if answer["granted"] is None:
            raise RuntimeError("the lock cannot be read")
        return answer["granted"]

    def install(dbapi_connection, _record):
        if hasattr(dbapi_connection, "create_function"):
            dbapi_connection.create_function("pg_try_advisory_lock", 1, lock)
            dbapi_connection.create_function("pg_advisory_unlock", 1, lambda _lock_id: 1)
        elif answer["granted"] != 1:
            raise RuntimeError("the lock cannot be read")

    engines = []

    def stub(engine):
        """A test that swaps in its own scheduler engine stubs that one too."""
        event.listen(engine, "connect", install)
        engines.append(engine)

    stub(database.scheduler_engine())
    answer["stub"] = stub
    yield answer
    for engine in engines:
        event.remove(engine, "connect", install)
    # Never leave the scheduler's pool (real connections, under Postgres)
    # cached for the next test to inherit.
    database.dispose_scheduler_engine()


def test_the_leader_lock_is_held_on_the_scheduler_pool(fresh_scheduler_pool, fake_advisory_lock):
    from app.services import background_scheduler as bs

    lock_db = bs._take_leader_lock()
    try:
        assert lock_db.engine is database.scheduler_engine()
        assert lock_db.get_execution_options()["isolation_level"] == "AUTOCOMMIT"
        assert database.scheduler_engine().pool.checkedout() == 1
    finally:
        lock_db.close()


@pytest.mark.parametrize("granted", [0, None], ids=["another-leader", "lock-unreadable"])
def test_a_process_that_does_not_lead_keeps_no_scheduler_pool(
    fresh_scheduler_pool, fake_advisory_lock, granted
):
    """The fleet budget reserves the scheduler's pool once, for the leader."""
    from app.services import background_scheduler as bs

    fake_advisory_lock["granted"] = granted

    assert bs._take_leader_lock() is None
    assert database._scheduler_engine is None


# Calls that wake the running scheduler. AsyncIOScheduler schedules its next
# wakeup from the context of the call that woke it, so one of these from a
# request or the lifespan moves every later job out of the scheduler's
# context: onto the web pool and the loop's default executor (review Minor 2:
# an interval job went from the scheduler's engine 4 times to app_engine 5).
_SCHEDULER_WAKERS = {"add_job", "modify_job", "reschedule_job", "resume", "wakeup"}
_STARTS_THE_SCHEDULER = ("app/services/background_scheduler.py", "start_scheduler")


def _scheduler_wakers(tree, path) -> list[str]:
    """Each call that wakes the scheduler, outside start_scheduler."""
    found = []

    def visit(node, function):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                visit(child, child.name)
                continue
            func = getattr(child, "func", None)
            if (
                isinstance(child, ast.Call)
                and isinstance(func, ast.Attribute)
                and func.attr in _SCHEDULER_WAKERS
                and (path, function) != _STARTS_THE_SCHEDULER
            ):
                found.append(f"{path}:{child.lineno} in {function}: {ast.unparse(func)}")
            visit(child, function)

    visit(tree, "<module>")
    return found


def test_nothing_outside_start_scheduler_wakes_the_scheduler():
    root = Path(__file__).resolve().parents[2]
    found = []
    for path in sorted((root / "app").rglob("*.py")):
        relative = path.relative_to(root).as_posix()
        found += _scheduler_wakers(ast.parse(path.read_text(encoding="utf-8")), relative)
    assert found == [], "\n".join(found)


def test_the_waker_ratchet_catches_a_planted_call():
    planted = ast.parse(
        "def start_scheduler():\n"
        "    scheduler.add_job(job, 'interval', minutes=5)\n"
        "async def lifespan(app):\n"
        "    scheduler.add_job(job, 'date')\n"
        "    scheduler.wakeup()\n"
    )
    assert _scheduler_wakers(planted, "app/services/background_scheduler.py") == [
        "app/services/background_scheduler.py:4 in lifespan: scheduler.add_job",
        "app/services/background_scheduler.py:5 in lifespan: scheduler.wakeup",
    ]
    # The exemption is start_scheduler in background_scheduler.py, not the name.
    assert len(_scheduler_wakers(planted, "app/main.py")) == 3


def test_the_pool_detail_reports_the_live_pool_or_else_the_share(monkeypatch, fresh_scheduler_pool):
    """Review Important 1. Where the scheduler runs, /health's pool detail
    states the pool it opened; elsewhere, the share the budget reserves."""
    monkeypatch.setitem(database._POOL, "scheduler_connections", 6)  # an override above

    assert database.get_pool_status()["scheduler_connections"] == 6
    live = _in_scheduler_context(lambda: SessionLocal().get_bind())
    assert database.get_pool_status()["scheduler_connections"] == live.pool.size()
    assert live.pool.size() == database.SCHEDULER_POOL_SIZE


_USAGE_MODEL = "p2t18-follow-up-usage-probe"


async def test_a_scheduled_usage_write_gets_a_connection_while_the_chainer_holds_its_lock(
    monkeypatch, caplog, fresh_scheduler_pool, fake_advisory_lock
):
    """Controller ruling 1. The leader lock holds one of the scheduler's
    connections, and the audit chainer holds two while it chains: its session's
    and its DistributedLock's. A job's LLM-usage write ran through
    asyncio.to_thread, on the loop's default executor and outside the scheduler
    threads, and needed one more connection than a threads-plus-lock pool had:
    after pool_timeout its cost row was lost. It now runs as a hop on the
    scheduler's threads, and the pool has a connection for the chainer's lock."""
    from types import SimpleNamespace

    from app.models.llm_usage_log import LLMUsageLog
    from app.services import audit_chain, llm_router
    from app.services import background_scheduler as bs

    create_tables(database.engine, [LLMUsageLog.__table__])
    # The scheduler's pool at its production size; pool_timeout is 2 s, not 30,
    # so a missing connection fails fast.
    monkeypatch.setattr(
        database,
        "_scheduler_engine",
        create_engine(
            database.app_engine.url,
            poolclass=QueuePool,
            pool_size=database.SCHEDULER_POOL_SIZE,
            max_overflow=0,
            pool_timeout=2,
        ),
    )
    fake_advisory_lock["stub"](database._scheduler_engine)
    chaining, release = threading.Event(), threading.Event()

    def enabled(db, clinic_id=None):  # the flag read runs on the chainer's session
        db.execute(text("SELECT 1"))
        return True

    def tip(db, spec):  # the chainer, holding both connections, pauses here once
        if not chaining.is_set():
            chaining.set()
            release.wait(10)
        raise RuntimeError("the probe stops the chain before it touches a row")

    from app.services import llm_usage_ledger

    wrote_on = []
    insert, finalise = llm_usage_ledger._insert_pending, llm_usage_ledger._finalise

    def recording_insert(*args):
        wrote_on.append(threading.current_thread().name)
        return insert(*args)

    def recording_finalise(*args):
        wrote_on.append(threading.current_thread().name)
        return finalise(*args)

    monkeypatch.setattr(audit_chain, "chain_is_enabled", enabled)
    monkeypatch.setattr(audit_chain, "_read_tip_hash", tip)
    monkeypatch.setattr(llm_usage_ledger, "_insert_pending", recording_insert)
    monkeypatch.setattr(llm_usage_ledger, "_finalise", recording_finalise)

    class _Router(llm_router.LLMRouter):
        def __init__(self):
            pass

        async def generate(self, *args, **kwargs):
            # One physical request through the write-ahead leaf (D4).
            async def send():
                return SimpleNamespace(usage=SimpleNamespace(input_tokens=10, output_tokens=20))

            await llm_usage_ledger.ledger_call(
                "anthropic", _USAGE_MODEL, send,
                usage=lambda r: (r.usage.input_tokens, r.usage.output_tokens),
            )
            return SimpleNamespace(text="{}", provider="anthropic", model=_USAGE_MODEL)

    async def the_scheduler():
        chainer = asyncio.ensure_future(bs.ai_audit_chain_job())
        try:
            await asyncio.get_running_loop().run_in_executor(None, chaining.wait, 10)
            await _Router().generate_subtask(prompt="a scheduled job's sub-task", max_tokens=1)
        finally:
            release.set()
            await chainer

    lock_db = bs._take_leader_lock()
    try:
        context = contextvars.copy_context()
        context.run(hop_executor.set, SCHEDULER_DB_EXECUTOR)
        with caplog.at_level(logging.ERROR):
            await asyncio.get_running_loop().create_task(the_scheduler(), context=context)
    finally:
        release.set()
        lock_db.close()
        with SessionLocal() as db:
            written = db.query(LLMUsageLog).filter_by(model=_USAGE_MODEL).count()
            db.query(LLMUsageLog).filter_by(model=_USAGE_MODEL).delete()
            db.commit()

    timeouts = [r.getMessage()[:120] for r in caplog.records if "QueuePool" in r.getMessage()]
    assert chaining.is_set(), "the chainer never held its lock"
    assert timeouts == [], "the usage write timed out on the scheduler's pool"
    assert written == 1, "the cost row was lost"
    # The reservation and the finalisation: both hops on the scheduler's threads.
    assert [name.startswith("scheduler-db") for name in wrote_on] == [True, True], wrote_on


def _wait_for(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("timed out waiting for the holders")
        time.sleep(0.01)


async def test_a_saturated_web_pool_and_a_busy_scheduler_do_not_wait_on_each_other(
    monkeypatch, tmp_path, caplog, fresh_scheduler_pool
):
    """The pool-exhaustion probe. The web pool is 2+0 with a 1 s pool_timeout;
    the scheduler's is built as in production, from the web engine's URL.

    First, two requests hold every web connection while the nine five-minute
    jobs run. Then the scheduler holds every connection of its own, as the
    leader lock, the chainer's lock and two long whole-job holders would, while
    two requests run.
    On one shared pool each side waited out pool_timeout on the other."""
    from app.services import medication_reminder_job, notification_jobs

    web = create_engine(
        f"sqlite:///{tmp_path}/probe.db",
        poolclass=QueuePool,
        pool_size=2,
        max_overflow=0,
        pool_timeout=1,
    )
    create_all_sqlite_safe(web, Base)
    monkeypatch.setattr(database, "app_engine", web)
    # The production session class, on the probe's web engine.
    factory = sessionmaker(
        class_=SessionLocal.class_, bind=web, autoflush=False, expire_on_commit=False
    )
    monkeypatch.setattr(notification_jobs, "SessionLocal", factory)
    monkeypatch.setattr(medication_reminder_job, "SessionLocal", factory)
    checkouts = {"web": 0, "all": 0}

    def on_web(*_):
        checkouts["web"] += 1

    def on_any(*_):
        checkouts["all"] += 1

    event.listen(web, "checkout", on_web)
    event.listen(Pool, "checkout", on_any)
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

    def holding(held, release):
        with factory() as db:
            try:
                db.execute(text("SELECT 1"))
                held.append("held")
            except Exception as exc:  # the pool timed out
                held.append(type(exc).__name__)
            release.wait(10)

    try:
        # 1. Requests (plain threads: no scheduler context) hold the web pool.
        release, requests = threading.Event(), []
        threads = [threading.Thread(target=holding, args=(requests, release)) for _ in range(2)]
        for thread in threads:
            thread.start()
        try:
            _wait_for(lambda: len(requests) == 2)
            before = dict(checkouts)
            token = hop_executor.set(SCHEDULER_DB_EXECUTOR)  # as start_on_scheduler_threads
            try:
                with caplog.at_level(logging.WARNING):
                    await asyncio.gather(*(job() for job in tick))
            finally:
                hop_executor.reset(token)
        finally:
            release.set()
            for thread in threads:
                thread.join(10)
        timeouts = [r.getMessage()[:90] for r in caplog.records if "QueuePool" in r.getMessage()]
        tick_on_web = checkouts["web"] - before["web"]
        tick_on_scheduler = checkouts["all"] - before["all"] - tick_on_web

        # 2. The scheduler holds its whole pool; requests run.
        release, holders = threading.Event(), []
        threads = []
        for _ in range(database.SCHEDULER_POOL_SIZE):
            context = contextvars.copy_context()
            context.run(hop_executor.set, SCHEDULER_DB_EXECUTOR)
            threads.append(threading.Thread(target=context.run, args=(holding, holders, release)))
        for thread in threads:
            thread.start()
        try:
            _wait_for(lambda: len(holders) == len(threads))

            def request():
                with factory() as db:
                    return db.execute(text("SELECT 1")).scalar()

            answers = await asyncio.gather(
                *(db_in_thread(request) for _ in range(2)), return_exceptions=True
            )
        finally:
            release.set()
            for thread in threads:
                thread.join(10)
    finally:
        event.remove(Pool, "checkout", on_any)
        web.dispose()

    assert requests == ["held", "held"]
    assert timeouts == [], timeouts
    assert tick_on_web == 0, f"the tick took {tick_on_web} web connections"
    assert tick_on_scheduler >= len(tick), "every job must have reached the database"
    assert holders == ["held"] * len(threads), holders
    assert [str(a) for a in answers] == ["1", "1"], answers


async def test_the_budget_and_health_report_the_scheduler_share(monkeypatch):
    """/health's budget condition and its pool detail both state the share.
    Called through httpx's ASGI transport: starlette.testclient is deprecated."""
    import httpx

    import app.core.config as config
    from app.main import app

    secret = "p2t18-follow-up-probe-secret"
    monkeypatch.setattr(config.settings, "CRON_SECRET", secret)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/health", headers={"X-Internal-Probe": secret})
    body = response.json()
    share = database.compute_pool_budget()["scheduler_connections"]

    assert share == SCHEDULER_DB_THREADS + 2
    assert body["db_pool_budget"]["scheduler_connections"] == share, body.get("db_pool_budget")
    assert body["db_pool"]["scheduler_connections"] == share, body.get("db_pool")
    assert isinstance(body["db_pool"]["scheduler_checked_out"], int)
