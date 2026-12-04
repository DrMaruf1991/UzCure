"""Runtime sessions carry statement and idle-in-transaction ceilings; admin sessions do not (R13).

ISOLATED-PG. Measured 2026-10-09 (read-only): statement_timeout and
idle_in_transaction_session_timeout were 0 for every role on staging and
preview, cluster-wide and per role (pg_db_role_setting empty). The deployed
app.db.database opened its runtime (APP_DATABASE_URL) and scheduler engines with
no server-side ceiling.

Each case runs app.db.database in a fresh interpreter, as a process boots: the
admin URL is the superuser test URL, the runtime URL is the gate's least-
privilege role (myrehab_app), exactly the split staging and preview run.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap

import pytest
from sqlalchemy.engine import make_url

TEST_URL = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif("postgresql" not in TEST_URL, reason="Requires isolated PostgreSQL")


def _runtime_url() -> str:
    url = make_url(TEST_URL)
    return url.set(username="myrehab_app", password="gate-app-pw").render_as_string(hide_password=False)


def _boot(script: str, **env: str) -> dict:
    child_env = {
        **os.environ,
        "DATABASE_URL": TEST_URL,
        "APP_DATABASE_URL": _runtime_url(),
        "DB_SSLMODE": "disable",
        **env,
    }
    done = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(script)],
        env=child_env, capture_output=True, text=True, timeout=120,
    )
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


_SHOW = """
import json
from sqlalchemy import text
from app.db import database
def show(conn):
    return [conn.execute(text("SHOW statement_timeout")).scalar(),
            conn.execute(text("SHOW idle_in_transaction_session_timeout")).scalar(),
            conn.execute(text("SELECT current_user")).scalar()]
with database.SessionLocal() as s:
    runtime = show(s.connection())
with database.scheduler_engine().connect() as c:
    scheduler = show(c)
with database.engine.connect() as c:
    admin = show(c)
print(json.dumps({"runtime": runtime, "scheduler": scheduler, "admin": admin}))
"""


def test_runtime_and_scheduler_sessions_have_ceilings_and_admin_has_none():
    seen = _boot(_SHOW)
    assert seen["runtime"][2] == "myrehab_app" and seen["scheduler"][2] == "myrehab_app"
    assert seen["runtime"][:2] == ["30s", "1min"], seen
    assert seen["scheduler"][:2] == ["30s", "1min"], seen
    assert seen["admin"][:2] == ["0", "0"], seen  # migrations, bootstrap, seeds


def test_the_ceilings_stop_a_runaway_statement_and_an_abandoned_transaction():
    seen = _boot(
        """
        import json, time
        from sqlalchemy import text
        from sqlalchemy.exc import DBAPIError
        from app.db import database
        out = {}
        with database.app_engine.connect() as c:
            try:
                c.execute(text("SELECT pg_sleep(1)"))
                out["statement"] = "ran"
            except DBAPIError as e:
                out["statement"] = type(e.orig).__name__
        with database.app_engine.connect() as c:
            c.execute(text("SELECT 1"))          # opens a transaction
            time.sleep(0.8)                       # left idle in it
            try:
                c.execute(text("SELECT 1"))
                out["idle"] = "survived"
            except DBAPIError as e:
                out["idle"] = "terminated"
        with database.engine.connect() as c:      # admin: no ceiling
            c.execute(text("SELECT pg_sleep(1)"))
            out["admin"] = "ran"
        print(json.dumps(out))
        """,
        DB_RUNTIME_STATEMENT_TIMEOUT_MS="200",
        DB_RUNTIME_IDLE_IN_TRANSACTION_TIMEOUT_MS="300",
    )
    assert seen == {"statement": "QueryCanceled", "idle": "terminated", "admin": "ran"}, seen
