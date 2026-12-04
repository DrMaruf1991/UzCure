#!/usr/bin/env python3
"""Read-only, zero-mock, zero-DB-write legacy job compatibility verifier against REAL uzcure_v4 APIs.

Root fixes over v2:
1. Never calls `Service(Settings())` (which raises TypeError: missing registry and store).
2. Never instantiates `PostgresStore` (which has no `list_recent` AND whose `recover_stale`
   called inside `Service.__init__` would MUTATE production jobs!).
3. Reads job rows strictly via read-only SQL (`default_transaction_read_only=on` +
   `SET TRANSACTION READ ONLY`) or from a read-only SQL JSONL stream on stdin/file.
4. Instantiates REAL `uzcure_v4.service.Service` with safe `MemoryStore()` and an explicit
   hash-verified read-only snapshot context (zero disk writes, zero DB writes).
5. Calls REAL `svc._resolve_job_registry(job)` AND reuses REAL `uzcure_v4.service._job_exercise_ids(job)`
   so nested `plan.phases[].exercises[].exercise_id` and `offered_by_need` pools are genuinely checked.
6. Verifies ALL missing-hash legacy jobs (e.g. 36), exact known manifest hashes, latest per-job
   binding, and unlisted-future-job fail-closed (`Conflict`). Never prints clinical cases/plans.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import sys
from typing import Any, Iterable

from uzcure_v4.config import Settings
from uzcure_v4.service import Conflict, Service, _job_exercise_ids, _load_verified_snapshot_rows
from uzcure_v4.store import MemoryStore


@dataclass(frozen=True)
class _VerifiedReadOnlyRegistry:
    """Minimal read-only registry context satisfying Service.__init__ without disk writes."""
    data_dir: Path
    content_hash: str
    by_id: dict[str, dict]
    neutral: dict


def load_jobs_readonly_postgres(database_url: str) -> list[dict[str, Any]]:
    """Read all rows from uzcure_v4_jobs inside a strictly READ ONLY transaction."""
    try:
        import psycopg
        with psycopg.connect(
            database_url,
            autocommit=False,
            connect_timeout=10,
            options="-c default_transaction_read_only=on -c statement_timeout=30000",
        ) as conn:
            with conn.cursor() as cur:
                cur.execute("SET TRANSACTION READ ONLY")
                cur.execute("SELECT result FROM uzcure_v4_jobs ORDER BY created_at ASC")
                rows = cur.fetchall()
            conn.rollback()
        return [r[0] if isinstance(r[0], dict) else json.loads(r[0]) for r in rows]
    except ImportError:
        import psycopg2
        conn = psycopg2.connect(
            database_url,
            connect_timeout=10,
            options="-c default_transaction_read_only=on -c statement_timeout=30000",
        )
        try:
            with conn.cursor() as cur:
                cur.execute("SET TRANSACTION READ ONLY")
                cur.execute("SELECT result FROM uzcure_v4_jobs ORDER BY created_at ASC")
                rows = cur.fetchall()
            conn.rollback()
            return [r[0] if isinstance(r[0], dict) else json.loads(r[0]) for r in rows]
        finally:
            conn.close()


def load_jobs_from_jsonl_lines(lines: Iterable[str]) -> list[dict[str, Any]]:
    jobs: list[dict[str, Any]] = []
    for raw in lines:
        s = raw.strip()
        if not s:
            continue
        obj = json.loads(s)
        if not isinstance(obj, dict):
            raise ValueError("Expected JSON object per job row")
        jobs.append(obj)
    return jobs


def verify_legacy_jobs_with_real_service(
    *,
    jobs: list[dict[str, Any]],
    snapshot_dir: Path,
    bindings_file: Path,
    old_hash: str,
    latest_hash: str,
    latest_job_id: str,
    expected_legacy_job_count: int,
) -> dict[str, Any]:
    """Verify every missing-hash legacy job using REAL uzcure_v4.service.Service + MemoryStore."""
    latest_snap_path = snapshot_dir / f"registry-{latest_hash}.jsonl"
    latest_by_id = _load_verified_snapshot_rows(latest_snap_path, latest_hash)
    old_snap_path = snapshot_dir / f"registry-{old_hash}.jsonl"
    _load_verified_snapshot_rows(old_snap_path, old_hash)

    reg_ctx = _VerifiedReadOnlyRegistry(
        data_dir=snapshot_dir,
        content_hash=latest_hash,
        by_id=latest_by_id,
        neutral={},
    )
    settings = Settings(
        legacy_registry_bindings_file=str(bindings_file),
        legacy_registry_hash=None,
        job_store="memory",
        data_dir=str(snapshot_dir),
        workers=1,
    )
    store = MemoryStore()
    svc = Service(settings, reg_ctx, store)
    try:
        status = svc.legacy_binding_status()
        if status.get("mode") != "manifest" or status.get("error") is not None:
            raise RuntimeError(f"Real Service failed to load legacy bindings manifest: {status}")

        legacy_jobs = [j for j in jobs if not j.get("registry_hash")]
        if len(legacy_jobs) != expected_legacy_job_count:
            raise RuntimeError(
                f"Expected {expected_legacy_job_count} missing-hash legacy jobs, found {len(legacy_jobs)}"
            )

        by_hash: dict[str, int] = {}
        total_referenced_ids = 0
        latest_job_resolved_hash: str | None = None

        for job in legacy_jobs:
            # REAL Service._resolve_job_registry enforces per-job / closed-epoch binding AND
            # calls REAL _job_exercise_ids(job), raising Conflict if any ID is absent from view.by_id.
            view = svc._resolve_job_registry(job)
            h = view.content_hash
            by_hash[h] = by_hash.get(h, 0) + 1
            refs = _job_exercise_ids(job)
            total_referenced_ids += len(refs)
            missing = [eid for eid in refs if eid not in view.by_id]
            if missing:
                raise Conflict(f"missing {len(missing)} exercise IDs for job {job.get('id')}")
            if job.get("id") == latest_job_id:
                latest_job_resolved_hash = h

        if latest_job_resolved_hash != latest_hash:
            raise RuntimeError(
                f"latest_job_id {latest_job_id} resolved to {latest_job_resolved_hash}, expected {latest_hash}"
            )
        if by_hash.get(old_hash, 0) < 1:
            raise RuntimeError(f"No legacy job resolved to expected old_hash {old_hash[:16]}")

        # Negative fail-closed check 1: unlisted future missing-hash job MUST raise Conflict
        try:
            svc._resolve_job_registry({
                "id": "probe-future-unlisted-job",
                "request_key": "probe-future-unlisted-key",
                "created_at": "2099-01-01T00:00:00Z",
                "plan": {"phases": []},
                "offered_by_need": {},
            })
            raise RuntimeError("SECURITY: unlisted future missing-hash job unexpectedly resolved")
        except Conflict:
            pass

        # Negative fail-closed check 2: unknown exercise_id inside plan.phases[].exercises[] MUST raise Conflict
        try:
            svc._resolve_job_registry({
                "id": "probe-missing-plan-ex-id",
                "request_key": "probe-missing-plan-ex-key",
                "created_at": "2026-11-25T12:00:00Z",
                "plan": {"phases": [{"name": "P1", "exercises": [{"exercise_id": "NONEXISTENT_EX_999999"}]}]},
                "offered_by_need": {},
            })
            raise RuntimeError("SECURITY: missing exercise_id in plan.phases[].exercises[] was not rejected")
        except Conflict:
            pass

        return {
            "ok": True,
            "total_jobs_read": len(jobs),
            "legacy_jobs_verified": len(legacy_jobs),
            "total_referenced_exercise_ids_checked": total_referenced_ids,
            "missing_exercise_ids": 0,
            "snapshot_counts": {k[:16]: v for k, v in sorted(by_hash.items())},
            "latest_job_id": latest_job_id,
            "latest_hash_prefix": latest_hash[:16],
            "manifest_sha256": status.get("sha256"),
            "unlisted_future_job_fail_closed": True,
            "missing_plan_exercise_id_fail_closed": True,
            "store_type": store.name,
            "db_writes": 0,
        }
    finally:
        svc.pool.shutdown(wait=False)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Read-only real-API legacy job verification (zero DB writes).")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--jobs-db-url", help="PostgreSQL URL for uzcure_v4_jobs (strictly read-only transaction).")
    src.add_argument("--jobs-jsonl-file", type=Path, help="JSONL file of uzcure_v4_jobs.result rows.")
    src.add_argument("--jobs-jsonl-stdin", action="store_true", help="Read JSONL uzcure_v4_jobs.result rows from stdin.")
    p.add_argument("--snapshot-dir", type=Path, required=True)
    p.add_argument("--bindings-file", type=Path, required=True)
    p.add_argument("--old-hash", required=True)
    p.add_argument("--latest-hash", required=True)
    p.add_argument("--latest-job-id", required=True)
    p.add_argument("--expected-legacy-count", type=int, default=36)
    args = p.parse_args(argv)

    if args.jobs_db_url:
        jobs = load_jobs_readonly_postgres(args.jobs_db_url)
    elif args.jobs_jsonl_file:
        jobs = load_jobs_from_jsonl_lines(args.jobs_jsonl_file.read_text(encoding="utf-8").splitlines())
    else:
        jobs = load_jobs_from_jsonl_lines(sys.stdin)

    summary = verify_legacy_jobs_with_real_service(
        jobs=jobs,
        snapshot_dir=args.snapshot_dir,
        bindings_file=args.bindings_file,
        old_hash=args.old_hash,
        latest_hash=args.latest_hash,
        latest_job_id=args.latest_job_id,
        expected_legacy_job_count=args.expected_legacy_count,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
