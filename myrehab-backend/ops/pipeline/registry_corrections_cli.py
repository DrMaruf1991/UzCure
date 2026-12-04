#!/usr/bin/env python3
"""Self-contained, zero-sibling-import CLI for atomic PostgreSQL registry corrections,
full-table clinical pre-image digest verification, and guarded forward-moving inverse rollback.

Designed to run inside the deployed API container (or isolated PG test container) via streamed
zip-bundle stdin transport:
- ZERO sibling module imports (works cleanly when extracted or executed from temp dir).
- ZERO host filesystem path assumptions inside the container.
- ZERO DB credentials on CLI argv or logs (reads app.core.config.settings.DATABASE_URL +
  DB_SSLMODE inside API container, or DATABASE_URL env var in isolated PG test container).
- Verifies exact SHA-256 of transaction.py and patches.jsonl before any DB call.
- Handles ALL 4 post-attempt rollback states cleanly and fail-closed:
    1. `never_applied`              -> 0 writes, proves full-table clinical digest == preimage_sha256
    2. `rolled_back_from_committed` -> applies inverse via normal revision trigger (version +2),
                                       proves full-table clinical digest == preimage_sha256
    3. `already_rolled_back`        -> idempotent replay, proves full-table clinical digest == preimage_sha256
    4. `mixed` / `concurrent_revision` / digest mismatch -> REFUSES fail-closed (exit 2)
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
from typing import Any, Iterator

import psycopg2


def file_sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def load_verified_tx_module(tx_module_path: Path, expected_sha256: str):
    raw = tx_module_path.read_bytes()
    raw_sha = hashlib.sha256(raw).hexdigest()
    lf_sha = hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()
    if expected_sha256 not in (raw_sha, lf_sha):
        raise RuntimeError(
            f"Transaction module SHA-256 mismatch: raw={raw_sha} lf={lf_sha} expected={expected_sha256}"
        )
    spec = importlib.util.spec_from_file_location("_verified_registry_tx", tx_module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load transaction module from {tx_module_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class JsonlPatchManifest:
    """Memory-bounded file-backed reiterable over JSONL patches (never a one-shot iterator)."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def __iter__(self) -> Iterator[dict[str, Any]]:
        with self.path.open("r", encoding="utf-8") as stream:
            for line in stream:
                s = line.strip()
                if s:
                    yield json.loads(s)


def connect_runtime_db(*, readonly: bool = False):
    """Connect using the API's own settings/env without ever accepting or printing credentials."""
    db_url = ""
    sslmode = ""
    try:
        from app.core.config import settings  # type: ignore[import-not-found]
        db_url = str(getattr(settings, "DATABASE_URL", "") or "")
        sslmode = str(getattr(settings, "DB_SSLMODE", "") or "")
    except Exception:
        pass
    if not db_url:
        db_url = os.environ.get("DATABASE_URL", "")
        sslmode = os.environ.get("DB_SSLMODE", "")
    if not db_url:
        raise RuntimeError("No DATABASE_URL available from API settings or environment")
    kwargs: dict[str, Any] = {"connect_timeout": 10}
    if sslmode and "sslmode=" not in db_url:
        kwargs["sslmode"] = sslmode
    if readonly:
        kwargs["options"] = "-c default_transaction_read_only=on -c statement_timeout=120000"
    conn = psycopg2.connect(db_url, **kwargs)
    conn.autocommit = False
    return conn


def compute_full_clinical_digest(conn, tx_mod) -> dict[str, Any]:
    """Compute full-table canonical clinical digest + protected counts in a READ ONLY transaction."""
    with conn.cursor() as cur:
        cur.execute("SET TRANSACTION READ ONLY")
        cur.execute(
            "SELECT count(*), "
            "count(*) FILTER (WHERE is_active AND approval_status = 'approved'), "
            "count(*) FILTER (WHERE is_active AND approval_status = 'pending_review'), "
            "count(*) FILTER (WHERE is_active AND video_status = 'verified') "
            "FROM public.exercise_library"
        )
        total_rows, offerable_rows, pending_rows, verified_videos = cur.fetchone()
        cur.execute("SELECT count(*) FROM public.exercise_relationships")
        graph_rows = cur.fetchone()[0]

    hasher = hashlib.sha256()
    row_count = 0
    with conn.cursor(name="v6_clinical_digest") as cur:
        cur.itersize = 64
        cur.execute("SELECT to_jsonb(e) FROM public.exercise_library e ORDER BY exercise_id")
        for (row,) in cur:
            if row_count:
                hasher.update(b"\n")
            csha = tx_mod.canonical_sha(tx_mod.clinical_state(row))
            hasher.update(f"{row['exercise_id']}:{csha}".encode("utf-8"))
            row_count += 1
    conn.rollback()
    return {
        "clinical_sha256": hasher.hexdigest(),
        "total_rows": total_rows,
        "offerable_rows": offerable_rows,
        "pending_review": pending_rows,
        "verified_videos": verified_videos,
        "graph_rows": graph_rows,
    }


def cmd_preimage_digest(args: argparse.Namespace) -> int:
    tx_mod = load_verified_tx_module(args.tx_module, args.expected_tx_sha256)
    conn = connect_runtime_db(readonly=True)
    try:
        info = compute_full_clinical_digest(conn, tx_mod)
    finally:
        conn.close()
    print(json.dumps(info, indent=2))
    return 0


def cmd_verify_preimage(args: argparse.Namespace) -> int:
    tx_mod = load_verified_tx_module(args.tx_module, args.expected_tx_sha256)
    conn = connect_runtime_db(readonly=True)
    try:
        info = compute_full_clinical_digest(conn, tx_mod)
    finally:
        conn.close()
    if info["clinical_sha256"] != args.expected_preimage_sha256:
        print(
            json.dumps({
                "ok": False,
                "error": "Full-table clinical pre-image digest mismatch",
                "expected": args.expected_preimage_sha256,
                "actual": info["clinical_sha256"],
            }),
            file=sys.stderr,
        )
        return 2
    print(json.dumps({"ok": True, **info}, indent=2))
    return 0


def cmd_apply(args: argparse.Namespace) -> int:
    tx_mod = load_verified_tx_module(args.tx_module, args.expected_tx_sha256)
    actual_patches_sha = file_sha256(args.patches)
    if actual_patches_sha != args.expected_patches_sha256:
        raise RuntimeError(f"patches.jsonl SHA-256 mismatch: {actual_patches_sha} != {args.expected_patches_sha256}")

    manifest = JsonlPatchManifest(args.patches)
    conn = connect_runtime_db(readonly=False)
    try:
        applied = tx_mod.apply_patchset(conn, manifest, release_id=args.release_id)
        total_touched = applied["applied"] + applied["already_applied"]
        if args.expected_changed is not None and total_touched != args.expected_changed:
            raise RuntimeError(f"Changed count mismatch: {total_touched} != {args.expected_changed}")

        # Optional test-only fault hook AFTER commit (proves commit/ack recovery safety)
        if os.environ.get("V6_TEST_FAIL_AFTER_COMMIT") == "1":
            raise RuntimeError("Simulated post-commit verification failure (data already committed in PG)")

        # Direct post-apply verification
        expected_reason = "Reviewed registry correction " + args.release_id
        by_eid = {
            p["exercise_id"]: (p["after_sha"], p["row_id"], p["before_version"] + 1)
            for p in manifest
            if not (p["before_sha"] == p["after_sha"] and not p["changes"])
        }
        post_digest = compute_full_clinical_digest(conn, tx_mod)
        if args.expected_total_rows is not None and post_digest["total_rows"] != args.expected_total_rows:
            raise RuntimeError(f"total_rows={post_digest['total_rows']} != {args.expected_total_rows}")
        if args.expected_pending_review is not None and post_digest["pending_review"] != args.expected_pending_review:
            raise RuntimeError(f"pending_review={post_digest['pending_review']} != {args.expected_pending_review}")
        if args.expected_verified_videos is not None and post_digest["verified_videos"] != args.expected_verified_videos:
            raise RuntimeError(f"verified_videos={post_digest['verified_videos']} != {args.expected_verified_videos}")
        if args.expected_graph_rows is not None and post_digest["graph_rows"] != args.expected_graph_rows:
            raise RuntimeError(f"graph_rows={post_digest['graph_rows']} != {args.expected_graph_rows}")

        checked = 0
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
        with conn.cursor(name="v6_post_apply_rows") as cur:
            cur.itersize = 32
            cur.execute(
                "SELECT to_jsonb(e) FROM public.exercise_library e WHERE exercise_id = ANY(%s)",
                (list(by_eid.keys()),),
            )
            for (row,) in cur:
                eid = row["exercise_id"]
                exp_sha, exp_row_id, exp_ver = by_eid[eid]
                got_sha = tx_mod.canonical_sha(tx_mod.clinical_state(row))
                if (got_sha, row["id"], row["version"], row.get("updated_by"), row.get("change_reason")) != (
                    exp_sha, exp_row_id, exp_ver, args.release_id, expected_reason
                ):
                    raise RuntimeError(f"Post-apply verification failed for {eid}")
                checked += 1
        conn.rollback()
        if checked != len(by_eid):
            raise RuntimeError(f"Verified {checked} rows, expected {len(by_eid)}")

        retry_res = None
        if not args.no_idempotent_retry:
            retry_res = tx_mod.apply_patchset(conn, manifest, release_id=args.release_id)
            if retry_res["applied"] != 0 or retry_res["already_applied"] != total_touched:
                raise RuntimeError(f"Idempotent retry invariant violated: {retry_res}")
            if retry_res["graph_sha256"] != applied["graph_sha256"]:
                raise RuntimeError("Graph digest changed during idempotent retry")

        print(json.dumps({
            "ok": True,
            "release_id": args.release_id,
            "patches_sha256": actual_patches_sha,
            "applied": applied,
            "retry": retry_res,
            "post_digest": post_digest,
            "verified_patched_rows": checked,
        }, indent=2))
        return 0
    finally:
        conn.close()


def cmd_rollback(args: argparse.Namespace) -> int:
    if args.rollback_release_id == args.forward_release_id:
        raise RuntimeError("rollback_release_id must differ from forward_release_id")
    tx_mod = load_verified_tx_module(args.tx_module, args.expected_tx_sha256)
    actual_inv_sha = file_sha256(args.inverse_patches)
    if actual_inv_sha != args.expected_inverse_sha256:
        raise RuntimeError(f"inverse patches SHA-256 mismatch: {actual_inv_sha} != {args.expected_inverse_sha256}")

    manifest = JsonlPatchManifest(args.inverse_patches)
    # In inverse patch: before_version = orig_ver + 1, before_sha = forward_after_sha, after_sha = orig_before_sha
    targets: dict[str, tuple[int, str, str]] = {}
    for p in manifest:
        if p["before_sha"] == p["after_sha"] and not p["changes"]:
            continue
        targets[p["exercise_id"]] = (p["before_version"], p["before_sha"], p["after_sha"])

    conn = connect_runtime_db(readonly=False)
    try:
        # Classify live DB state across ALL target rows strictly read-only first
        row_states: set[str] = set()
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
        with conn.cursor(name="v6_classify_rb") as cur:
            cur.itersize = 32
            cur.execute(
                "SELECT to_jsonb(e) FROM public.exercise_library e WHERE exercise_id = ANY(%s)",
                (list(targets.keys()),),
            )
            seen = 0
            for (row,) in cur:
                seen += 1
                eid = row["exercise_id"]
                fwd_ver, fwd_after_sha, orig_before_sha = targets[eid]
                csha = tx_mod.canonical_sha(tx_mod.clinical_state(row))
                ver = row["version"]
                upd_by = row.get("updated_by")
                if ver == fwd_ver - 1 and csha == orig_before_sha:
                    row_states.add("never_applied")
                elif ver == fwd_ver and csha == fwd_after_sha and upd_by == args.forward_release_id:
                    row_states.add("committed_forward")
                elif ver == fwd_ver + 1 and csha == orig_before_sha and upd_by == args.rollback_release_id:
                    row_states.add("already_rolled_back")
                else:
                    row_states.add(f"concurrent_or_drift:{eid}:v{ver}:by={upd_by}")
        conn.rollback()

        if seen != len(targets):
            raise RuntimeError(f"REFUSED rollback: found {seen} rows, expected {len(targets)}")
        if len(row_states) != 1:
            raise RuntimeError(f"REFUSED rollback: mixed or concurrent revision state detected: {sorted(row_states)[:5]}")

        state = next(iter(row_states))
        if state.startswith("concurrent_or_drift:"):
            raise RuntimeError(f"REFUSED rollback: concurrent revision or attribution drift: {state}")

        applied = None
        outcome = state
        if state == "committed_forward":
            applied = tx_mod.apply_patchset(conn, manifest, release_id=args.rollback_release_id)
            outcome = "rolled_back_from_committed"

        # Mandatory full-table clinical pre-image digest verification (NOT just counts!)
        final_digest = compute_full_clinical_digest(conn, tx_mod)
        if args.expected_graph_rows is not None and final_digest["graph_rows"] != args.expected_graph_rows:
            raise RuntimeError(f"Graph rows drifted: {final_digest['graph_rows']} != {args.expected_graph_rows}")
        if final_digest["clinical_sha256"] != args.expected_preimage_sha256:
            raise RuntimeError(
                f"REFUSED: post-rollback full clinical digest {final_digest['clinical_sha256']} "
                f"!= expected pre-image {args.expected_preimage_sha256}"
            )

        print(json.dumps({
            "ok": True,
            "outcome": outcome,
            "forward_release_id": args.forward_release_id,
            "rollback_release_id": args.rollback_release_id,
            "restored_clinical_sha256": final_digest["clinical_sha256"],
            "verified_rows": len(targets),
            "version_bump_from_orig": 0 if outcome == "never_applied" else 2,
            "applied": applied,
            "digest": final_digest,
        }, indent=2))
        return 0
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Self-contained V6 registry corrections & rollback CLI.")
    sub = p.add_subparsers(dest="cmd", required=True)

    pd = sub.add_parser("preimage-digest")
    pd.add_argument("--tx-module", type=Path, required=True)
    pd.add_argument("--expected-tx-sha256", required=True)

    vp = sub.add_parser("verify-preimage")
    vp.add_argument("--tx-module", type=Path, required=True)
    vp.add_argument("--expected-tx-sha256", required=True)
    vp.add_argument("--expected-preimage-sha256", required=True)

    ap = sub.add_parser("apply")
    ap.add_argument("--tx-module", type=Path, required=True)
    ap.add_argument("--expected-tx-sha256", required=True)
    ap.add_argument("--patches", type=Path, required=True)
    ap.add_argument("--expected-patches-sha256", required=True)
    ap.add_argument("--release-id", required=True)
    ap.add_argument("--expected-changed", type=int, default=None)
    ap.add_argument("--expected-total-rows", type=int, default=None)
    ap.add_argument("--expected-pending-review", type=int, default=None)
    ap.add_argument("--expected-verified-videos", type=int, default=None)
    ap.add_argument("--expected-graph-rows", type=int, default=None)
    ap.add_argument("--no-idempotent-retry", action="store_true")

    rb = sub.add_parser("rollback")
    rb.add_argument("--tx-module", type=Path, required=True)
    rb.add_argument("--expected-tx-sha256", required=True)
    rb.add_argument("--inverse-patches", type=Path, required=True)
    rb.add_argument("--expected-inverse-sha256", required=True)
    rb.add_argument("--forward-release-id", required=True)
    rb.add_argument("--rollback-release-id", required=True)
    rb.add_argument("--expected-preimage-sha256", required=True)
    rb.add_argument("--expected-graph-rows", type=int, default=None)

    args = p.parse_args(argv)
    try:
        if args.cmd == "preimage-digest":
            return cmd_preimage_digest(args)
        if args.cmd == "verify-preimage":
            return cmd_verify_preimage(args)
        if args.cmd == "apply":
            return cmd_apply(args)
        return cmd_rollback(args)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
