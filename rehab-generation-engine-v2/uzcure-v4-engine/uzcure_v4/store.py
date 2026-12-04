"""Job store: in-memory (tests / single demo) or Postgres table uzcure_v4_jobs (production; sql/001_uzcure_v4_jobs.sql).

Every store keeps SNAPSHOTS: save() copies the job, get() returns a copy. The worker thread keeps mutating its own
job object while API threads serialise what the store holds — they never share a live object (audit S3).
"""
from __future__ import annotations

import json
import threading

STATUS_FIELDS = ("id", "status", "engine_version", "created_at", "finished_at", "error", "release", "degraded")


def _snapshot(job: dict) -> dict:
    return json.loads(json.dumps(job, ensure_ascii=False, default=str))


def status_view(job: dict) -> dict:
    """Small polling payload (a few hundred bytes instead of the 100–600 KB result)."""
    out = {k: job.get(k) for k in STATUS_FIELDS if k in job}
    out["steps"] = [{"name": s.get("name"), "status": s.get("status"), "seconds": s.get("seconds")} for s in job.get("steps", [])]
    return out


class MemoryStore:
    name = "memory"

    def __init__(self) -> None:
        self._jobs: dict[str, dict] = {}
        self._lock = threading.Lock()

    def save(self, job: dict) -> None:
        snap = _snapshot(job)
        with self._lock:
            self._jobs[job["id"]] = snap

    def get(self, job_id: str) -> dict | None:
        with self._lock:
            j = self._jobs.get(job_id)
        return _snapshot(j) if j else None

    def get_status(self, job_id: str) -> dict | None:
        with self._lock:
            j = self._jobs.get(job_id)
            return status_view(j) if j else None

    def find_done(self, request_key: str) -> dict | None:
        with self._lock:
            for j in reversed(list(self._jobs.values())):
                if j["request_key"] == request_key and j["status"] == "done":
                    return _snapshot(j)
        return None

    def recover_stale(self, instance: str = "") -> int:
        return 0  # nothing survives a restart in memory

    def check(self) -> dict:
        return {"store": self.name, "ok": True}


class PostgresStore:
    name = "postgres"

    def __init__(self, database_url: str) -> None:
        import psycopg

        self._psycopg = psycopg
        self._url = database_url
        self.check(raise_on_error=True)

    def _conn(self):
        # bounded: a slow database never holds an API thread or a worker for long
        return self._psycopg.connect(self._url, autocommit=True, connect_timeout=5,
                                     options="-c statement_timeout=5000")

    def save(self, job: dict) -> None:
        with self._conn() as c:
            c.execute(
                "INSERT INTO uzcure_v4_jobs (id, request_key, status, engine_version, result) VALUES (%s,%s,%s,%s,%s) "
                "ON CONFLICT (id) DO UPDATE SET status=EXCLUDED.status, result=EXCLUDED.result, updated_at=now()",
                (job["id"], job["request_key"], job["status"], job["engine_version"],
                 json.dumps(job, ensure_ascii=False, default=str)))

    def get(self, job_id: str) -> dict | None:
        with self._conn() as c:
            row = c.execute("SELECT result FROM uzcure_v4_jobs WHERE id=%s", (job_id,)).fetchone()
        return _as_dict(row[0]) if row else None

    def get_status(self, job_id: str) -> dict | None:
        cols = ", ".join(f"result->'{k}'" for k in STATUS_FIELDS) + ", result->'steps'"
        with self._conn() as c:
            row = c.execute(f"SELECT {cols} FROM uzcure_v4_jobs WHERE id=%s", (job_id,)).fetchone()
        if not row:
            return None
        # psycopg already decodes jsonb into Python values (str, dict, list): use them as they are
        job = {k: v for k, v in zip(STATUS_FIELDS, row[:-1]) if v is not None}
        job["steps"] = row[-1] or []
        return status_view(job)

    def find_done(self, request_key: str) -> dict | None:
        with self._conn() as c:
            row = c.execute("SELECT result FROM uzcure_v4_jobs WHERE request_key=%s AND status='done' "
                            "ORDER BY created_at DESC LIMIT 1", (request_key,)).fetchone()
        return _as_dict(row[0]) if row else None

    def recover_stale(self, instance: str = "") -> int:
        """Jobs this instance left queued/running before a restart can never finish: close them as retryable (audit
        S4). Only this instance's jobs — another live instance sharing the table keeps its own."""
        err = json.dumps({"code": "SERVICE_RESTARTED", "retryable": True,
                          "message": "the service restarted while this job was in progress; submit it again"})
        with self._conn() as c:
            cur = c.execute(
                "UPDATE uzcure_v4_jobs SET status='error', updated_at=now(), "
                "result = jsonb_set(jsonb_set(result, '{status}', '\"error\"'), '{error}', %s::jsonb) "
                "WHERE status IN ('queued','running') AND coalesce(result->>'instance', '') = %s", (err, instance))
            return cur.rowcount or 0

    def check(self, raise_on_error: bool = False) -> dict:
        try:
            with self._conn() as c:
                c.execute("SELECT 1 FROM uzcure_v4_jobs LIMIT 1")
            return {"store": self.name, "ok": True}
        except Exception as e:  # noqa: BLE001
            msg = f"uzcure_v4_jobs not reachable ({type(e).__name__}); apply sql/001_uzcure_v4_jobs.sql"
            if raise_on_error:
                raise RuntimeError(msg) from None
            return {"store": self.name, "ok": False, "error": msg}


def _as_dict(v) -> dict:
    return v if isinstance(v, dict) else json.loads(v)


def make_store(s) -> MemoryStore | PostgresStore:
    if s.job_store == "postgres":
        if not s.jobs_database_url:
            raise RuntimeError("V4_JOB_STORE=postgres needs V4_JOBS_DATABASE_URL or DATABASE_URL")
        return PostgresStore(s.jobs_database_url)
    return MemoryStore()
