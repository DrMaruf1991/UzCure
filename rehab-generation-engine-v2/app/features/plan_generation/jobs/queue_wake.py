"""Cross-process wake of the job dispatcher: PostgreSQL LISTEN/NOTIFY (RC-8).

The dispatcher's wake (`worker._DISPATCH_WAKE`) is an in-process asyncio.Event. A job
queued by ANOTHER process -- another gunicorn worker, the mobile API, a script, the
recovery sweep of a sibling -- waited for the idle poll (`worker._IDLE_POLL_SECONDS`,
5 s); the live replays measured 0.6-3.8 s of queue time from exactly that.

alembic v1183 makes PostgreSQL announce every row that becomes `queued` on
plan_generation_jobs (`pg_notify(CHANNEL, id)` from a trigger, delivered at commit, so
every enqueue path is covered, including ones that bypass the application). Each
process keeps ONE dedicated connection that LISTENs, in a daemon thread (select() on the
socket works under every event loop; the asyncio loop's add_reader does not exist on
Windows' proactor loop), and sets the wake through `loop.call_soon_threadsafe`.

The idle poll stays as the fallback, and the fallback is visible: `status()` reports
whether the listener is up and how many wakes it delivered; the dispatcher logs
`plan_job_claimed_by_idle_poll` whenever a job was claimed by the poll rather than a
wake, and the listener logs `plan_job_wake_listener_down` / `_up` on every change.
"""
from __future__ import annotations

import logging
import select
import threading
import time
from typing import Any, Callable

logger = logging.getLogger(__name__)

CHANNEL = "plan_generation_job_queued"
# Reconnect back-off while the listening connection is down; the poll covers the gap.
_RETRY_SECONDS = (1.0, 2.0, 5.0, 10.0, 30.0)
# select() timeout: how quickly a stop request is noticed.
_SELECT_SECONDS = 1.0

_state: dict[str, Any] = {
    "listening": False,
    "wakes": 0,
    "last_error": None,
    "since": None,
}
_thread: threading.Thread | None = None
_stop = threading.Event()


def status() -> dict[str, Any]:
    """What the cross-process wake is doing now (for the dispatch log line and readiness)."""
    return dict(_state)


def _dsn() -> str | None:
    """The runtime (API) role's URL: the role the dispatcher's own sessions use."""
    from app.db.database import app_engine

    if app_engine.dialect.name != "postgresql":
        return None
    url = app_engine.url.set(drivername="postgresql")
    return url.render_as_string(hide_password=False)


def _listen_forever(dsn: str, wake: Callable[[], None]) -> None:
    import psycopg2

    failures = 0
    while not _stop.is_set():
        conn = None
        try:
            conn = psycopg2.connect(dsn, application_name="plan_job_wake_listener")
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute(f"LISTEN {CHANNEL}")
            if not _state["listening"]:
                logger.info("plan_job_wake_listener_up channel=%s", CHANNEL)
            _state.update(listening=True, last_error=None, since=time.time())
            failures = 0
            # Anything queued while the listener was down is found by this wake.
            wake()
            while not _stop.is_set():
                ready, _, _ = select.select([conn], [], [], _SELECT_SECONDS)
                if not ready:
                    continue
                conn.poll()
                if conn.notifies:
                    conn.notifies.clear()
                    _state["wakes"] += 1
                    wake()
        except Exception as exc:  # the poll keeps serving the queue; say so
            if _state["listening"] or _state["last_error"] is None:
                logger.warning(
                    "plan_job_wake_listener_down error=%s: jobs queued by other processes "
                    "now wait for the idle poll", type(exc).__name__,
                )
            _state.update(listening=False, last_error=type(exc).__name__)
            _stop.wait(_RETRY_SECONDS[min(failures, len(_RETRY_SECONDS) - 1)])
            failures += 1
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
    _state["listening"] = False


def start(loop: Any, event: Any) -> bool:
    """Start this process's listener (idempotent). Returns whether one runs."""
    global _thread
    if _thread is not None and _thread.is_alive():
        return True
    dsn = _dsn()
    if dsn is None:
        return False
    _stop.clear()

    def wake() -> None:
        try:
            loop.call_soon_threadsafe(event.set)
        except RuntimeError:  # the loop closed under us: nothing left to wake
            _stop.set()

    _thread = threading.Thread(
        target=_listen_forever, args=(dsn, wake), name="plan-job-wake-listener", daemon=True
    )
    _thread.start()
    return True


def stop(timeout: float = 3.0) -> None:
    global _thread
    _stop.set()
    if _thread is not None:
        _thread.join(timeout)
    _thread = None
