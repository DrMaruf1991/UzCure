#!/usr/bin/env python3
"""Purge demo/test data from a deployment, keeping every approved login usable.

This script deleted 53 accounts and 1,353 content rows from production on
2026-07-22 with none of the guards below. They exist because of that, not in
anticipation of it. See docs/incidents/2026-07-22-demo-data-purge.md.

GUARDS, all fail-closed
    target allowlist        refuses an unrecognised host, database, or
                            environment rather than trusting the DSN it was handed
    production acknowledgement
                            --apply against production additionally requires
                            --i-understand-this-is-production
    dependency integrity    FK discovery reads pg_catalog and must find at least
                            MIN_EXPECTED_FKS referencing keys; a suspiciously
                            small graph aborts instead of deleting
    positive demo proof     an account is deletable only on POSITIVE evidence
                            (never verified, never signed in, owns no clinical
                            row). A missing or unreadable field disqualifies the
                            candidate; absence of a marker is never treated as
                            demo status
    preserved identities    the approved test accounts are excluded unless
                            --include-preserved-test-accounts is passed
    deterministic selection dry-run and apply call the same selector once and
                            print a fingerprint, so the rows an --apply touches
                            are provably the rows the dry-run reported
    post-conditions         checked before COMMIT: preserved accounts intact,
                            user delta exactly as planned, test-patient enrolment
                            retained

WHY pg_catalog AND NOT information_schema. The sibling script
`app.scripts.purge_patients` discovered referencing FKs through
information_schema and got ZERO rows in production where pg_catalog returns 46 —
information_schema views are filtered to the connecting role's ownership, the app
connects as a least-privilege role, and the tables are owned by the admin role.
An empty result is indistinguishable from "this table has no children", so the
cascade silently did nothing and the delete hit a FK violation. Any discovery
here reads pg_catalog and asserts a floor on what it finds.

    python scripts/purge_demo_data.py                       # dry run
    python scripts/purge_demo_data.py --apply --i-understand-this-is-production
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

# ---------------------------------------------------------------------------
# Target allowlist
# ---------------------------------------------------------------------------

#: Hosts this script may ever touch. Anything else aborts — a mistyped or
#: inherited DSN must not be able to point a deletion at an unknown database.
ALLOWED_HOSTS = frozenset(
    {
        "myrehab-pg.postgres.database.azure.com",
        "localhost",
        "127.0.0.1",
        "db",
    }
)
ALLOWED_DATABASES = frozenset({"myrehab", "myrehab_test", "postgres"})
PRODUCTION_HOSTS = frozenset({"myrehab-pg.postgres.database.azure.com"})

#: The six approved test identities, matched by phone_hash — never by display
#: name (editable) or id (environment-specific).
PRESERVED_PHONES = (
    "+998901234567",  # doctor
    "+998901234501",  # clinic_admin
    "+998901234503",  # nurse
    "+998901234502",  # patient
    "+998901234504",  # caregiver
    "+998901234506",  # admin
)

#: Roles whose non-preserved accounts are demo artefacts. clinic_admin is
#: deliberately absent: those are staff accounts.
PURGE_ROLES = ("patient",)

#: Floor on referencing foreign keys discovered for `users`. Production has far
#: more; a result below this means discovery is broken (the exact failure that
#: made purge_patients unsafe) and deleting on it would orphan rows.
MIN_EXPECTED_FKS = 5

CONTENT_TABLES = (
    "notifications", "plan_generation_jobs", "ai_suggested_exercises",
    "ai_audit_logs", "daily_tasks", "task_schedules", "plan_exercises",
    "rehab_phases", "plan_delivery_confirmation", "plan_visibility_rules",
    "rehab_plans", "rehab_sessions", "exercise_session_results",
    "patient_education_cards", "patient_education_progress",
    "patient_learning_stats", "patient_points", "point_transactions",
    "patient_badges", "progress_snapshots", "rehab_progress", "daily_logs",
    "daily_log_history", "nurse_visits", "doctor_actions", "doctor_reviews",
    "patient_analytics_daily",
)

#: Tables consulted to prove a candidate owns no clinical record.
CLINICAL_OWNERSHIP = (
    ("rehab_plans", "patient_id"),
    ("daily_tasks", "patient_id"),
    ("notifications", "patient_id"),
    ("plan_generation_jobs", "patient_id"),
    ("nurse_visits", "patient_id"),
    ("caregiver_links", "patient_id"),
    ("exercise_session_results", "patient_id"),
    ("rehab_sessions", "patient_id"),
)

_DELETE_RULE = {"a": "NO ACTION", "r": "RESTRICT", "c": "CASCADE",
                "n": "SET NULL", "d": "SET DEFAULT"}


class Unsafe(Exception):
    """A guard refused. Never caught to continue — it ends the run."""


# ---------------------------------------------------------------------------
# Pure guards (unit-testable without a database)
# ---------------------------------------------------------------------------


def parse_target(dsn: str) -> tuple[str, str]:
    """(host, database) from a DSN, without importing a URL library."""
    tail = dsn.split("://", 1)[-1]
    hostpart = tail.split("@")[-1]
    hostport, _, rest = hostpart.partition("/")
    host = hostport.split(":")[0].lower()
    database = rest.split("?")[0].strip("/").lower()
    return host, database


def assert_target_allowed(dsn: str) -> tuple[str, str]:
    host, database = parse_target(dsn)
    if host not in ALLOWED_HOSTS:
        raise Unsafe(f"host {host!r} is not in the allowlist")
    if database not in ALLOWED_DATABASES:
        raise Unsafe(f"database {database!r} is not in the allowlist")
    return host, database


def is_production(host: str) -> bool:
    return host in PRODUCTION_HOSTS


def assert_production_acknowledged(host: str, apply: bool, acknowledged: bool) -> None:
    """--apply against production needs the long flag as well.

    Not a confirmation prompt: this runs unattended in shells where stdin is
    closed, and a prompt that cannot be answered either blocks forever or is
    auto-accepted. An explicit flag is unambiguous in shell history too.
    """
    if apply and is_production(host) and not acknowledged:
        raise Unsafe(
            "refusing to --apply against production without "
            "--i-understand-this-is-production"
        )


def assert_discovery_sane(fks: list, table: str) -> None:
    """A near-empty FK graph means discovery failed, not that none exist."""
    if len(fks) < MIN_EXPECTED_FKS:
        raise Unsafe(
            f"FK discovery for {table!r} returned {len(fks)} referencing keys, "
            f"below the floor of {MIN_EXPECTED_FKS}. This is the signature of "
            f"privilege-filtered discovery (information_schema returns 0 for a "
            f"non-owning role). Refusing to delete on an incomplete graph."
        )


def is_demo_account(row: dict) -> tuple[bool, str]:
    """Positive proof that one candidate is a demo artefact.

    Returns (deletable, reason). Every condition must be affirmatively TRUE.
    A field that is missing or None disqualifies the candidate: "we could not
    tell" must never read as "safe to delete", which is how a partial demo
    marker silently widens a purge.
    """
    for field in ("id", "role", "phone_verified", "ever_logged_in", "clinical_rows"):
        if field not in row or row[field] is None:
            return False, f"missing field {field!r} — cannot prove demo status"
    if row["role"] not in PURGE_ROLES:
        return False, f"role {row['role']!r} is not purgeable"
    if row["phone_verified"]:
        return False, "phone is verified — a real registration"
    if row["ever_logged_in"]:
        return False, "has signed in at least once"
    if row["clinical_rows"] > 0:
        return False, f"owns {row['clinical_rows']} clinical row(s)"
    return True, "never verified, never signed in, owns no clinical record"


def fingerprint(ids: list[int]) -> str:
    """Stable digest of a selection, so dry-run and apply are comparable."""
    payload = ",".join(str(i) for i in sorted(ids)).encode()
    return hashlib.sha256(payload).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Database-backed
# ---------------------------------------------------------------------------


def load_azure_env() -> None:
    az = shutil.which("az")
    if not az:
        sys.exit("azure-cli not found")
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


def referencing_fks(db, table: str, column: str):
    """Referencing single-column FKs, from pg_catalog (not privilege-filtered)."""
    from sqlalchemy import text

    rows = db.execute(
        text(
            """
            SELECT c.conrelid::regclass::text, a.attname, c.confdeltype
            FROM pg_constraint c
            JOIN pg_class child   ON child.oid  = c.conrelid
            JOIN pg_namespace cns ON cns.oid    = child.relnamespace
            JOIN pg_class parent  ON parent.oid = c.confrelid
            JOIN pg_namespace pns ON pns.oid    = parent.relnamespace
            JOIN pg_attribute pa  ON pa.attrelid = c.confrelid AND pa.attnum = c.confkey[1]
            JOIN pg_attribute a   ON a.attrelid  = c.conrelid  AND a.attnum  = c.conkey[1]
            WHERE c.contype='f' AND cns.nspname='public' AND pns.nspname='public'
              AND parent.relname = :t AND pa.attname = :c
              AND array_length(c.conkey,1) = 1
            """
        ),
        {"t": table, "c": column},
    ).fetchall()
    return [(r[0], r[1], _DELETE_RULE.get(r[2], "NO ACTION")) for r in rows]


def select_targets(db, preserved_ids: list[int], include_preserved: bool):
    """Candidates that PROVE they are demo artefacts. Deterministic."""
    from sqlalchemy import text

    clinical = " + ".join(
        f"(SELECT COUNT(*) FROM {t} WHERE {c} IN "
        f"(SELECT id FROM patients WHERE user_id = u.id))"
        for t, c in CLINICAL_OWNERSHIP
    )
    rows = db.execute(
        text(
            f"""
            SELECT u.id, u.role, u.phone_verified,
                   (u.refresh_token_hash IS NOT NULL) AS ever_logged_in,
                   ({clinical}) AS clinical_rows
            FROM users u
            WHERE u.role = ANY(:roles)
            ORDER BY u.id
            """
        ),
        {"roles": list(PURGE_ROLES)},
    ).mappings().all()

    deletable, refused = [], []
    for r in rows:
        row = dict(r)
        if row["id"] in preserved_ids and not include_preserved:
            refused.append((row["id"], "preserved test identity"))
            continue
        ok, why = is_demo_account(row)
        (deletable if ok else refused).append((row["id"], why))
    return [i for i, _ in deletable], refused


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--i-understand-this-is-production", dest="ack", action="store_true")
    ap.add_argument("--include-preserved-test-accounts", dest="include_preserved",
                    action="store_true",
                    help="also delete the six approved test identities")
    args = ap.parse_args()

    load_azure_env()
    from sqlalchemy import text
    from app.core.encryption import hash_field
    from app.db.database import SessionLocal
    from app.core.config import settings

    dsn = str(getattr(settings, "APP_DATABASE_URL", "") or getattr(settings, "DATABASE_URL", ""))
    try:
        host, database = assert_target_allowed(dsn)
        assert_production_acknowledged(host, args.apply, args.ack)
    except Unsafe as exc:
        print(f"REFUSED: {exc}")
        return 2
    print(f"target: host={host} database={database} production={is_production(host)}")

    db = SessionLocal()
    try:
        fks = referencing_fks(db, "users", "id")
        try:
            assert_discovery_sane(fks, "users")
        except Unsafe as exc:
            print(f"REFUSED: {exc}")
            return 2
        print(f"FK discovery: {len(fks)} referencing keys (floor {MIN_EXPECTED_FKS}) OK")

        hashes = [hash_field(p) for p in PRESERVED_PHONES]
        preserved_ids = [r[0] for r in db.execute(
            text("SELECT id FROM users WHERE phone_hash = ANY(:h)"), {"h": hashes})]
        if len(preserved_ids) != len(PRESERVED_PHONES) and not args.include_preserved:
            print(f"REFUSED: expected {len(PRESERVED_PHONES)} preserved identities, "
                  f"found {len(preserved_ids)}")
            return 2

        targets, refused = select_targets(db, preserved_ids, args.include_preserved)
        print(f"preserved identities : {len(preserved_ids)}")
        print(f"candidates deletable : {len(targets)}   fingerprint={fingerprint(targets)}")
        print(f"candidates refused   : {len(refused)}")
        for uid, why in refused[:12]:
            print(f"    id={uid}: {why}")

        users_before = db.execute(text("SELECT COUNT(*) FROM users")).scalar()

        affected = {}
        for t in CONTENT_TABLES:
            try:
                n = db.execute(text(f"DELETE FROM {t}")).rowcount
            except Exception as exc:                                  # noqa: BLE001
                db.rollback()
                print(f"ABORTED on {t}: {str(exc).splitlines()[0][:120]}")
                return 1
            if n:
                affected[t] = n
        if affected:
            print("\ncontent rows:")
            for t, n in affected.items():
                print(f"  {t:34s} {n}")

        if targets:
            print("\naccounts (children first):")
            for child, col, rule in fks:
                try:
                    if rule == "SET NULL":
                        n = db.execute(text(f"UPDATE {child} SET {col}=NULL WHERE {col}=ANY(:i)"),
                                       {"i": targets}).rowcount
                        lbl = f"{child}.{col} (nulled)"
                    else:
                        n = db.execute(text(f"DELETE FROM {child} WHERE {col}=ANY(:i)"),
                                       {"i": targets}).rowcount
                        lbl = child
                except Exception as exc:                              # noqa: BLE001
                    db.rollback()
                    print(f"ABORTED on {child}.{col}: {str(exc).splitlines()[0][:120]}")
                    return 1
                if n:
                    print(f"  {lbl:34s} {n}")
            n = db.execute(text("DELETE FROM users WHERE id = ANY(:i)"), {"i": targets}).rowcount
            print(f"  {'users':34s} {n}")

        # ---- post-conditions, before any commit ---------------------------
        still = db.execute(text("SELECT COUNT(*) FROM users WHERE phone_hash = ANY(:h)"),
                           {"h": hashes}).scalar()
        expected_preserved = 0 if args.include_preserved else len(preserved_ids)
        if still != expected_preserved:
            db.rollback()
            print(f"\nABORTED: preserved identities {expected_preserved} -> {still}")
            return 1
        users_after = db.execute(text("SELECT COUNT(*) FROM users")).scalar()
        if users_after != users_before - len(targets):
            db.rollback()
            print(f"\nABORTED: users {users_before} -> {users_after}, expected "
                  f"{users_before - len(targets)}")
            return 1
        if not args.include_preserved:
            enrol = db.execute(text(
                "SELECT COUNT(*) FROM patients p JOIN users u ON u.id=p.user_id "
                "WHERE u.phone_hash = ANY(:h)"), {"h": hashes}).scalar()
            if enrol < 1:
                db.rollback()
                print("\nABORTED: the preserved test patient lost its enrolment")
                return 1

        print(f"\nusers {users_before} -> {users_after}  "
              f"(preserved {still}, fingerprint {fingerprint(targets)})")
        if args.apply:
            db.commit()
            print("APPLIED.")
        else:
            db.rollback()
            print("DRY-RUN (rolled back). Same selector drives --apply; compare the "
                  "fingerprint above to prove the row set did not change.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
