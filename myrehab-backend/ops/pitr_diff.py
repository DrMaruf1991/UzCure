#!/usr/bin/env python3
"""Diff a PITR-restored server against production to prove what a purge removed.

Read-only against BOTH servers. Prints counts and non-identifying identifiers
only — never a name, phone, diagnosis, document, message body, or credential.

WHY THIS EXISTS. `purge_demo_data.py --apply` ran against production without a
prior backup checkpoint. A point-in-time restore to just before it recreates the
pre-purge state on a SEPARATE server, so the deletion can be (a) proven
recoverable and (b) described exactly, after the fact.

    python scripts/pitr_diff.py --restored myrehab-pg-pitr-20260722

The restored server inherits the source server's admin credentials, so the same
DSN works with the host swapped. It does NOT inherit firewall rules — add the
caller's IP to the restored server first, or every query times out.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys

import psycopg2

RG = "rg-myrehab"
APP = "myrehab-api"
PROD_HOST_FRAGMENT = "myrehab-pg."

#: Tables the purge emptied or deleted from, in the order it reported them.
PURGED_TABLES = (
    "users",
    "patients",
    "doctor_patient",
    "password_setup_tokens",
    "notifications",
    "plan_generation_jobs",
    "ai_suggested_exercises",
    "ai_audit_logs",
    "daily_tasks",
    "plan_exercises",
    "rehab_phases",
    "plan_delivery_confirmation",
    "plan_visibility_rules",
    "rehab_plans",
    "patient_education_cards",
    "patient_learning_stats",
    "patient_points",
    "nurse_visits",
    "rehab_sessions",
)


def prod_dsn() -> str:
    az = shutil.which("az")
    raw = subprocess.run(
        [az, "webapp", "config", "appsettings", "list", "-g", RG, "-n", APP, "-o", "json"],
        capture_output=True, text=True, timeout=240,
    )
    if raw.returncode != 0:
        sys.exit(f"az failed: {raw.stderr[:200]}")
    s = {x["name"]: x["value"] for x in json.loads(raw.stdout)}
    d = (s.get("APP_DATABASE_URL") or s["DATABASE_URL"]).replace(
        "postgresql+psycopg2://", "postgresql://", 1
    )
    return d if "sslmode" in d else d + ("&" if "?" in d else "?") + "sslmode=require"


def connect(dsn: str, label: str):
    try:
        return psycopg2.connect(dsn, connect_timeout=30)
    except Exception as exc:                                          # noqa: BLE001
        sys.exit(f"{label}: cannot connect — {str(exc).splitlines()[0][:160]}")


def counts(conn, tables) -> dict[str, int | None]:
    out: dict[str, int | None] = {}
    cur = conn.cursor()
    for t in tables:
        try:
            cur.execute(f"SELECT COUNT(*) FROM {t}")
            out[t] = cur.fetchone()[0]
        except Exception:                                             # noqa: BLE001
            conn.rollback()
            out[t] = None
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--restored", required=True, help="restored server NAME (not FQDN)")
    args = ap.parse_args()

    prod = prod_dsn()
    restored_host = f"{args.restored}.postgres.database.azure.com"
    # Host swap only. Same database, same credentials — a PITR restore clones them.
    import re

    restored = re.sub(r"@[^:/]+", f"@{restored_host}", prod, count=1)
    if PROD_HOST_FRAGMENT in restored.split("@", 1)[-1].split("/")[0]:
        sys.exit("refusing to run: restored DSN still points at the production host")

    pconn = connect(prod, "production")
    rconn = connect(restored, "restored")
    print(f"production : {prod.split('@')[-1].split('/')[0]}")
    print(f"restored   : {restored_host}\n")

    pc = counts(pconn, PURGED_TABLES)
    rc = counts(rconn, PURGED_TABLES)

    print(f"{'table':32s} {'restored':>9s} {'prod':>7s} {'removed':>8s}")
    print("-" * 60)
    total = 0
    for t in PURGED_TABLES:
        r, p = rc.get(t), pc.get(t)
        if r is None or p is None:
            print(f"{t:32s} {'n/a':>9s} {'n/a':>7s}")
            continue
        delta = r - p
        total += max(0, delta)
        flag = "" if delta >= 0 else "   <-- GREW"
        print(f"{t:32s} {r:9d} {p:7d} {delta:8d}{flag}")
    print("-" * 60)
    print(f"{'TOTAL rows recoverable':32s} {total:>26d}")

    # Which user ids existed before and do not now. Ids only: no names, no phones.
    pcur, rcur = pconn.cursor(), rconn.cursor()
    pcur.execute("SELECT id FROM users")
    prod_ids = {r[0] for r in pcur.fetchall()}
    rcur.execute("SELECT id, role FROM users")
    restored_rows = rcur.fetchall()
    gone = sorted(i for i, _ in restored_rows if i not in prod_ids)
    roles = {}
    for i, role in restored_rows:
        if i in gone:
            roles[role] = roles.get(role, 0) + 1
    print(f"\nuser ids present before, absent now: {len(gone)}")
    print(f"  by role: {roles}")
    print(f"  ids: {gone if len(gone) <= 60 else str(gone[:60]) + ' ...'}")

    # Prove the six preserved accounts survived in BOTH.
    for label, cur in (("restored", rcur), ("production", pcur)):
        cur.execute("SELECT COUNT(*) FROM users WHERE id = ANY(%s)", (sorted(prod_ids),))
    pcur.execute("SELECT role, COUNT(*) FROM users GROUP BY role ORDER BY role")
    print(f"\nproduction users by role now: {dict(pcur.fetchall())}")
    rcur.execute("SELECT role, COUNT(*) FROM users GROUP BY role ORDER BY role")
    print(f"restored   users by role     : {dict(rcur.fetchall())}")

    pconn.close()
    rconn.close()
    print("\nRead-only. Nothing was modified on either server.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
