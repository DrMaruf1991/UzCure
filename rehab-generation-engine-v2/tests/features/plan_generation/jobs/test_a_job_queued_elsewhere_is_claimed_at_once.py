"""RC-8: a job queued by one process is claimed by another process's dispatcher at once.

Two real processes on PostgreSQL. Process A (this test) commits a queued job as a plain SQL
row, the way another API worker, the mobile API or a script does. Process B
(_dispatcher_process.py) runs the real dispatcher. Before the fix B's only wake was an
in-process asyncio.Event, so B claimed at its next idle poll (worker._IDLE_POLL_SECONDS =
5 s). alembic v1183 announces every row that becomes queued (pg_notify at commit) and B's
listener (queue_wake) wakes its dispatcher.

The poll stays as the fallback and says so: with the listener down the job is still
claimed (within the poll interval) and B logs plan_job_claimed_by_idle_poll and
plan_job_wake_listener_down.
"""
from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from tests.migrations._deploy_role_database import (
    BACKEND_DIR,
    PG_TEST_URL,
    alembic_as_owner,
    deploy_role_database,
)

pytestmark = pytest.mark.skipif(not PG_TEST_URL, reason="requires PostgreSQL (TEST_DATABASE_URL)")

_CHILD = Path(__file__).with_name("_dispatcher_process.py")


class _Process:
    def __init__(self, db, *, listener: bool):
        env = dict(os.environ)
        env.pop("TEST_DATABASE_URL", None)
        env.update(
            DATABASE_URL=db.owner_url,
            APP_DATABASE_URL=db.app_url,
            API_DATABASE_CONTEXT_GUARD="true",
            PYTHONPATH=str(BACKEND_DIR),
            PYTHONIOENCODING="utf-8",
            O47_WAKE_LISTENER="on" if listener else "off",
        )
        self.proc = subprocess.Popen(
            [sys.executable, str(_CHILD)], cwd=BACKEND_DIR, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        )
        self.lines: queue.Queue[str] = queue.Queue()
        self.stderr: list[str] = []
        threading.Thread(target=self._read, args=(self.proc.stdout, True), daemon=True).start()
        threading.Thread(target=self._read, args=(self.proc.stderr, False), daemon=True).start()

    def _read(self, stream, stdout: bool) -> None:
        for line in stream:
            (self.lines.put if stdout else self.stderr.append)(line.rstrip("\n"))

    def expect(self, prefix: str, timeout: float) -> str:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                line = self.lines.get(timeout=max(0.05, deadline - time.monotonic()))
            except queue.Empty:
                break
            if line.startswith(prefix):
                return line
        raise AssertionError(f"process B never printed {prefix!r}; stderr:\n" + "\n".join(self.stderr[-40:]))

    def close(self) -> None:
        self.proc.kill()
        self.proc.wait(timeout=10)


def _seed(url: str) -> None:
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO clinics (id, name, slug) VALUES (31, 'Wake', 'wake-31')"))
            conn.execute(text(
                "INSERT INTO users (id, role, is_active, phone_verified, created_at, updated_at) "
                "VALUES (31, 'doctor', true, true, now(), now())"))
    finally:
        engine.dispose()


def _enqueue_elsewhere(url: str) -> tuple[str, float]:
    job_id = str(uuid.uuid4())
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO plan_generation_jobs "
                "(id, status, doctor_id, clinic_id, request_hash, request_payload, created_at) "
                "VALUES (:id, 'queued', 31, 31, :id, decode('00', 'hex'), now())"), {"id": job_id})
        committed = time.time()
    finally:
        engine.dispose()
    return job_id, committed


def test_another_processes_job_is_claimed_well_under_the_poll_interval():
    with deploy_role_database("o47wake") as db:
        alembic_as_owner(db, "upgrade", "head")
        _seed(db.superuser_url)
        b = _Process(db, listener=True)
        try:
            assert b.expect("READY", 60) == "READY listening=True"
            latencies = []
            for _ in range(3):
                job_id, committed = _enqueue_elsewhere(db.superuser_url)
                claimed = b.expect(f"CLAIMED {job_id}", 10)
                _, _, at, by_poll = claimed.split(" ")
                latencies.append(float(at) - committed)
                assert by_poll == "by_poll=False", claimed
                time.sleep(0.3)
            # The idle poll is 5 s; a wake is a round trip.
            assert max(latencies) < 1.0, latencies
        finally:
            b.close()


def test_without_the_listener_the_poll_still_claims_and_says_so():
    with deploy_role_database("o47poll") as db:
        alembic_as_owner(db, "upgrade", "head")
        _seed(db.superuser_url)
        b = _Process(db, listener=False)
        try:
            assert b.expect("READY", 60) == "READY listening=False"
            job_id, committed = _enqueue_elsewhere(db.superuser_url)
            claimed = b.expect(f"CLAIMED {job_id}", 12)
            assert claimed.endswith("by_poll=True"), claimed
            assert float(claimed.split(" ")[2]) - committed < 6.0
            time.sleep(0.5)
            log = "\n".join(b.stderr)
            assert "plan_job_wake_listener_down" in log
            assert f"plan_job_claimed_by_idle_poll job_id={job_id} wake_listener=down" in log
        finally:
            b.close()
