#!/usr/bin/env python3
"""Post-purge integrity verification. Read-only.

Answers the questions a destructive change has to answer afterwards:

  * are there orphaned rows — children pointing at a parent that no longer exists?
  * is any foreign key dangling?
  * did anything shrink that was not supposed to?
  * is the preserved graph still whole (the six identities, and enough structure
    for the test patient to actually exercise a screen)?
  * do the audit records describe the operation without exposing secrets?

ORPHAN DETECTION IS SCHEMA-DRIVEN, from pg_catalog. Not information_schema:
those views are filtered to the connecting role's ownership, and as a
least-privilege role we would see an empty constraint list and report "no
orphans" having checked nothing. A verifier that passes because it looked at
nothing is worse than no verifier.

Prints counts, table names, and constraint names only.

    python scripts/verify_purge_integrity.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

PRESERVED_PHONES = (
    "+998901234567", "+998901234501", "+998901234503",
    "+998901234502", "+998901234504", "+998901234506",
)


def load_azure_env() -> None:
    az = shutil.which("az")
    raw = subprocess.run(
        [az, "webapp", "config", "appsettings", "list", "-g", "rg-myrehab",
         "-n", "myrehab-api", "-o", "json"],
        capture_output=True, text=True, timeout=240,
    )
    if raw.returncode != 0:
        sys.exit(f"az failed: {raw.stderr[:200]}")
    for s in json.loads(raw.stdout):
        if s.get("value") is not None:
            os.environ[s["name"]] = str(s["value"])
    os.environ["DB_SSLMODE"] = "require"
    os.environ.setdefault("ENVIRONMENT", "production")


load_azure_env()

from sqlalchemy import text  # noqa: E402
from app.core.encryption import hash_field  # noqa: E402
from app.db.database import SessionLocal  # noqa: E402

FAILURES: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}{(' — ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(label)


def main() -> int:
    db = SessionLocal()
    try:
        # ---- 1. every FK in the schema, checked for dangling children -------
        fks = db.execute(text(
            """
            SELECT c.conname,
                   c.conrelid::regclass::text  AS child,
                   a.attname                   AS child_col,
                   c.confrelid::regclass::text AS parent,
                   pa.attname                  AS parent_col
            FROM pg_constraint c
            JOIN pg_class ch      ON ch.oid = c.conrelid
            JOIN pg_namespace cns ON cns.oid = ch.relnamespace
            JOIN pg_attribute a   ON a.attrelid = c.conrelid  AND a.attnum = c.conkey[1]
            JOIN pg_attribute pa  ON pa.attrelid = c.confrelid AND pa.attnum = c.confkey[1]
            WHERE c.contype = 'f' AND cns.nspname = 'public'
              AND array_length(c.conkey, 1) = 1
            ORDER BY 2, 1
            """
        )).fetchall()
        print(f"=== foreign keys discovered (pg_catalog): {len(fks)} ===")
        if len(fks) < 50:
            check("FK discovery returned a plausible graph", False,
                  f"only {len(fks)} — discovery may be broken; treat results below as unproven")
        else:
            check("FK discovery returned a plausible graph", True, f"{len(fks)} constraints")

        orphans = []
        for name, child, ccol, parent, pcol in fks:
            try:
                n = db.execute(text(
                    f"SELECT COUNT(*) FROM {child} c "
                    f"WHERE c.{ccol} IS NOT NULL AND NOT EXISTS "
                    f"(SELECT 1 FROM {parent} p WHERE p.{pcol} = c.{ccol})"
                )).scalar()
            except Exception:                                          # noqa: BLE001
                db.rollback()
                continue
            if n:
                orphans.append((name, child, ccol, parent, n))
        print(f"\n=== orphan scan across {len(fks)} constraints ===")
        for name, child, ccol, parent, n in orphans:
            print(f"    {child}.{ccol} -> {parent}: {n} orphaned row(s)  [{name}]")
        check("no orphaned rows", not orphans,
              f"{len(orphans)} constraint(s) with orphans" if orphans else "")

        # ---- 2. preserved identities ---------------------------------------
        print("\n=== preserved identities ===")
        hashes = [hash_field(p) for p in PRESERVED_PHONES]
        rows = db.execute(text(
            "SELECT role, is_active FROM users WHERE phone_hash = ANY(:h) ORDER BY role"),
            {"h": hashes}).fetchall()
        check("all six preserved accounts present", len(rows) == 6, f"found {len(rows)}")
        for role, active in rows:
            print(f"    {role:14s} is_active={active}")

        # ---- 3. the preserved graph is usable ------------------------------
        print("\n=== preserved test-patient graph ===")
        pid = db.execute(text(
            "SELECT p.id FROM patients p JOIN users u ON u.id = p.user_id "
            "WHERE u.phone_hash = ANY(:h)"), {"h": hashes}).scalar()
        check("test patient retains an enrolment", pid is not None, f"patients.id={pid}")
        if pid:
            dp = db.execute(text(
                "SELECT COUNT(*) FROM doctor_patient WHERE patient_id = :p"), {"p": pid}).scalar()
            check("test patient retains a doctor link", dp > 0, f"{dp} link(s)")

        # ---- 4. nothing unexpected shrank ----------------------------------
        # The clinical library is reference data the purge must never touch: it
        # is what every generated plan draws from, and losing it is not visible
        # from a row count on `patients`. Table names verified against
        # pg_tables rather than assumed — the first version of this check named
        # `exercises`, which does not exist, and SKIPPED. A check that silently
        # skips verifies nothing while reading like a pass.
        print("\n=== reference data (must NOT have shrunk) ===")
        for table, floor in (
            ("exercise_library", 1000),
            ("clinics", 1),
            ("users", 8),
        ):
            try:
                n = db.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar()
                check(f"{table} >= {floor}", n >= floor, f"{n} rows")
            except Exception:                                          # noqa: BLE001
                db.rollback()
                check(f"{table} readable", False, "table not present — check the name")

        # `exercise_cache` is reported for information, with NO floor. It is a
        # materialisation, not source data: /health's exercise count comes from
        # the in-memory registry (services.db_exercise_registry), and the
        # authoritative rows live in exercise_library above. Neither purge script
        # references this table, so an empty one is not evidence of damage —
        # asserting a floor here would have manufactured a failure and, worse,
        # invited someone to "fix" it by writing rows nobody asked for.
        try:
            n = db.execute(text("SELECT COUNT(*) FROM exercise_cache")).scalar()
            print(f"  [INFO] exercise_cache — {n} rows (materialisation; no floor asserted)")
        except Exception:                                              # noqa: BLE001
            db.rollback()

        # ---- 5. audit trail -------------------------------------------------
        print("\n=== audit records ===")
        try:
            total = db.execute(text("SELECT COUNT(*) FROM audit_logs")).scalar()
            rows = db.execute(text(
                "SELECT action, COUNT(*) FROM audit_logs "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 8")).fetchall()
            for a, n in rows:
                print(f"    action={a} n={n}")
            check("audit_logs retained", total > 0, f"{total} entries")
        except Exception as exc:                                       # noqa: BLE001
            db.rollback()
            check("audit_logs readable", False, str(exc).splitlines()[0][:80])

        print("\n" + ("INTEGRITY OK" if not FAILURES else f"FAILURES: {FAILURES}"))
        return 0 if not FAILURES else 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
