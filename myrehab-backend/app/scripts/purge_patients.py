"""Purge specific patient records (and their clinical data graph) from a deployment.

Why this exists
---------------
Testing/demo left real ``patients`` rows in the live database (e.g. two empty
records — "Sardor Ismoilov", "Malika Abdullaeva" — that show in the doctor
worklist with no plan/risk). There is no ``is_demo`` marker on ``patients``, so
they cannot be swept by a flag; they must be targeted explicitly by id/name/phone
and removed with their whole referencing graph.

Design guarantees (roots, not symptoms)
---------------------------------------
* **Credentials are never touched.** The script operates ONLY on the ``patients``
  subtree. It never DELETEs or UPDATEs a row in ``users``. Every login — the six
  seeded test accounts and any real account — survives untouched. (A patient's
  display name/phone live on the linked ``users`` row, which is read-only here.)
* **Seeded test patient is hard-guarded.** Any target whose linked user is one of
  the six ``seed_test_users.TEST_USERS`` (matched by ``phone_hash``) is refused,
  even if explicitly named — so the always-present QA "Test Patient" can never be
  deleted by accident.
* **The cascade is schema-driven, so it can't rot.** Instead of a hand-written
  list of child tables (which silently goes stale as the schema grows), the
  referencing foreign keys are discovered at runtime from ``information_schema``
  and walked recursively, honouring each FK's declared delete rule:
    - ``CASCADE`` / ``NO ACTION`` / ``RESTRICT`` → recurse into the child rows and
      delete them depth-first (we drive the ordering ourselves; we never rely on
      the DB's own CASCADE, which would fail if a deeper level is RESTRICT).
    - ``SET NULL`` → null the referencing column (honour the schema's audit-
      retention intent; keep the child row). If a legacy schema contradicts
      itself by declaring ``SET NULL`` on a ``NOT NULL`` column, delete that
      dependent row graph instead; attempting the impossible update would roll
      back the entire purge.
  A new table that references ``patients`` is handled automatically, with no code
  change here — the class of "orphan / FK-violation after patient delete" cannot
  recur.
* **Unconstrained patient references are schema-driven too.** Production has
  append-only audit/evidence tables with a ``patient_id`` column but no declared
  FK. PostgreSQL cannot cascade those rows, so the script discovers every such
  column from ``pg_catalog`` and deletes matching rows explicitly. ``--orphan-refs``
  also removes legacy rows whose parent patient was deleted before this guard
  existed, while preserving every reference to a patient that still exists.
* **Dry-run is the default and exercises the real delete path.** Everything runs
  inside ONE transaction; ``--apply`` commits, otherwise it rolls back. The row
  counts printed in a dry-run are therefore the exact rows an ``--apply`` would
  remove — not an estimate.
* **Post-condition assertion.** Before committing, the script re-verifies the
  ``users`` row count is unchanged and every seeded account still exists; if not,
  it aborts (rolls back) rather than commit a surprise.

Usage
-----
    # 1) See what's in the DB and pick the ids to remove:
    python -m app.scripts.purge_patients --list

    # 2) Dry-run the deletion (shows every row it WOULD delete, deletes nothing):
    python -m app.scripts.purge_patients --id 5 --id 9
    python -m app.scripts.purge_patients --name "Sardor Ismoilov" --name "Malika Abdullaeva"

    # 3) Commit it:
    python -m app.scripts.purge_patients --id 5 --id 9 --apply

    # 4) Remove legacy patient_id rows whose patient no longer exists:
    python -m app.scripts.purge_patients --orphan-refs       # dry-run
    python -m app.scripts.purge_patients --orphan-refs --apply
"""

from __future__ import annotations

import argparse
import logging
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.core.encryption import hash_field  # noqa: E402
from app.db.database import engine  # noqa: E402

logger = logging.getLogger(__name__)

PATIENTS_TABLE = "patients"
PATIENTS_PK = "id"
_MAINTENANCE_TRIGGERS = (("evidence_ledger", "trg_immutable_ledger"),)

# Purging is a schema-maintenance operation, not an application request.  It
# deliberately uses the admin engine (DATABASE_URL), while normal traffic stays
# on the least-privilege APP_DATABASE_URL engine.  The evidence ledger trigger
# can only be suspended by its table owner and only inside this transaction.
MaintenanceSessionLocal = sessionmaker(
    autocommit=False, autoflush=False, bind=engine, expire_on_commit=False
)


# ----------------------------------------------------------------------------
# Seeded-account guard
# ----------------------------------------------------------------------------
def _protected_user_ids(db) -> set[int]:
    """User ids of the six seeded QA accounts — never deletable, never touched."""
    from app.seeds.seed_test_users import TEST_USERS

    hashes = [hash_field(phone) for (_label, phone, _role) in TEST_USERS]
    rows = db.execute(
        text("SELECT id FROM users WHERE phone_hash = ANY(:hashes)"),
        {"hashes": hashes},
    ).fetchall()
    return {r[0] for r in rows}


# ----------------------------------------------------------------------------
# FK graph introspection (schema-driven cascade)
# ----------------------------------------------------------------------------
#: pg_constraint.confdeltype -> the information_schema spelling this script uses.
_DELETE_RULE = {
    "a": "NO ACTION",
    "r": "RESTRICT",
    "c": "CASCADE",
    "n": "SET NULL",
    "d": "SET DEFAULT",
}


def _referencing_fks(db, table: str, column: str):
    """Return [(child_table, child_column, delete_rule)] for every single-column
    FK that points at ``table.column`` (i.e. children of these rows).

    READS pg_catalog, NOT information_schema.

    The information_schema version of this query returned ZERO rows in
    production while pg_catalog returned 46. information_schema views are
    privilege-filtered: `constraint_column_usage` only exposes constraints whose
    REFERENCED table the current role owns. The app connects as `myrehab_app`
    (least privilege) and the tables are owned by `myrehabadmin`, so the entire
    cascade discovery silently resolved to "this table has no children" and the
    script went straight to `DELETE FROM patients`, hitting
    doctor_patient_patient_id_fkey.

    Silently, is the important word. An empty result is indistinguishable from
    "no referencing tables exist", so the documented guarantee above — that a new
    referencing table is handled automatically and FK violations cannot recur —
    was inert in the only environment that matters. It passed in tests because
    the test role owns the tables it creates.

    pg_catalog is not privilege-filtered, so discovery no longer depends on who
    is connected. Composite FKs are excluded (array_length = 1) exactly as
    before: this script walks single-column parent keys only.
    """
    rows = db.execute(
        text(
            """
            SELECT child.relname             AS child_table,
                   a.attname                  AS child_column,
                   c.confdeltype              AS del
            FROM pg_constraint c
            JOIN pg_class     child  ON child.oid  = c.conrelid
            JOIN pg_namespace cns    ON cns.oid    = child.relnamespace
            JOIN pg_class     parent ON parent.oid = c.confrelid
            JOIN pg_namespace pns    ON pns.oid    = parent.relnamespace
            JOIN pg_attribute pa     ON pa.attrelid = c.confrelid
                                    AND pa.attnum   = c.confkey[1]
            JOIN pg_attribute a      ON a.attrelid  = c.conrelid
                                    AND a.attnum    = c.conkey[1]
            WHERE c.contype = 'f'
              AND cns.nspname = 'public'
              AND pns.nspname = 'public'
              AND parent.relname = :parent_table
              AND pa.attname     = :parent_column
              AND array_length(c.conkey, 1) = 1
            """
        ),
        {"parent_table": table, "parent_column": column},
    ).fetchall()
    return [(r[0], r[1], _DELETE_RULE.get(r[2], "NO ACTION")) for r in rows]


def _primary_key(db, table: str) -> str | None:
    row = db.execute(
        text(
            """
            SELECT kcu.column_name
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
              ON tc.constraint_name = kcu.constraint_name
             AND tc.table_schema   = kcu.table_schema
            WHERE tc.constraint_type = 'PRIMARY KEY'
              AND tc.table_schema = 'public'
              AND tc.table_name = :t
            LIMIT 1
            """
        ),
        {"t": table},
    ).fetchone()
    return row[0] if row else None


def _column_is_nullable(db, table: str, column: str) -> bool:
    """Return whether ``table.column`` can legally accept NULL.

    PostgreSQL permits a foreign key to declare ``ON DELETE SET NULL`` even when
    the referencing column is ``NOT NULL``. Such a constraint is valid at DDL
    time but fails at runtime. Production has contained exactly that legacy
    shape (``mdt_teams.patient_id``), so the delete walker must inspect the
    column as well as the FK action before deciding how to clear a child row.
    """
    row = db.execute(
        text(
            """
            SELECT is_nullable
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = :table_name
              AND column_name = :column_name
            """
        ),
        {"table_name": table, "column_name": column},
    ).fetchone()
    if row is None:
        raise RuntimeError(f"column metadata not found for {table}.{column}")
    return row[0] == "YES"


def _patient_id_tables(db) -> list[str]:
    """Return every public table containing a live ``patient_id`` column.

    ``pg_catalog`` is intentional: the production app role does not own the
    tables, so ``information_schema`` can silently hide metadata from it.
    """
    rows = db.execute(
        text(
            """
            SELECT cls.relname
            FROM pg_class cls
            JOIN pg_namespace ns ON ns.oid = cls.relnamespace
            JOIN pg_attribute attr ON attr.attrelid = cls.oid
            WHERE ns.nspname = 'public'
              AND cls.relkind IN ('r', 'p')
              AND attr.attname = 'patient_id'
              AND attr.attnum > 0
              AND NOT attr.attisdropped
              AND cls.relname NOT IN ('patients', 'users')
            ORDER BY cls.relname
            """
        )
    ).fetchall()
    return [row[0] for row in rows]


def _unconstrained_patient_id_tables(db) -> list[str]:
    """Return patient_id tables PostgreSQL cannot cascade from patients.id."""
    constrained = {
        table
        for table, column, _rule in _referencing_fks(db, PATIENTS_TABLE, PATIENTS_PK)
        if column == "patient_id"
    }
    return [table for table in _patient_id_tables(db) if table not in constrained]


def _quoted_table(db, table: str) -> str:
    """Quote a catalog-sourced identifier with the active SQL dialect."""
    return db.bind.dialect.identifier_preparer.quote_identifier(table)


def _delete_unconstrained_patient_refs(db, ids: list[int], plan: dict) -> None:
    """Delete non-FK patient_id rows for explicitly purged patient ids."""
    if not ids:
        return
    for table in _unconstrained_patient_id_tables(db):
        quoted = _quoted_table(db, table)
        pk = _primary_key(db, table)
        if pk:
            row_ids = [
                row[0]
                for row in db.execute(
                    text(f'SELECT "{pk}" FROM {quoted} WHERE patient_id = ANY(:ids)'),
                    {"ids": ids},
                ).fetchall()
            ]
            _cascade_delete(db, table, pk, row_ids, plan, set())
        else:
            res = db.execute(
                text(f"DELETE FROM {quoted} WHERE patient_id = ANY(:ids)"),
                {"ids": ids},
            )
            if res.rowcount:
                plan[table] = plan.get(table, 0) + res.rowcount


def _delete_orphan_patient_refs(db, plan: dict) -> None:
    """Delete only non-FK patient_id rows whose parent patient is absent."""
    for table in _unconstrained_patient_id_tables(db):
        quoted = _quoted_table(db, table)
        predicate = (
            "child.patient_id IS NOT NULL AND NOT EXISTS ("
            "SELECT 1 FROM patients parent WHERE parent.id = child.patient_id)"
        )
        pk = _primary_key(db, table)
        if pk:
            row_ids = [
                row[0]
                for row in db.execute(
                    text(f'SELECT child."{pk}" FROM {quoted} child WHERE {predicate}')
                ).fetchall()
            ]
            _cascade_delete(db, table, pk, row_ids, plan, set())
        else:
            res = db.execute(text(f"DELETE FROM {quoted} child WHERE {predicate}"))
            if res.rowcount:
                plan[table] = plan.get(table, 0) + res.rowcount


def _count_orphan_patient_refs(db) -> dict[str, int]:
    """Return non-zero orphan counts for every unconstrained patient_id table."""
    counts: dict[str, int] = {}
    for table in _unconstrained_patient_id_tables(db):
        quoted = _quoted_table(db, table)
        count = db.execute(
            text(
                f"SELECT count(*) FROM {quoted} child "
                "WHERE child.patient_id IS NOT NULL "
                "AND NOT EXISTS ("
                "SELECT 1 FROM patients parent WHERE parent.id = child.patient_id"
                ")"
            )
        ).scalar()
        if count:
            counts[table] = count
    return counts


def _suspend_maintenance_triggers(db) -> list[tuple[str, str]]:
    """Transactionally suspend explicitly approved immutable-ledger triggers.

    PostgreSQL ``ALTER TABLE ... DISABLE TRIGGER`` is transactional. A crash,
    exception, or dry-run rollback restores the trigger automatically. Normal
    application sessions cannot perform this operation because they do not own
    the table.
    """
    disabled: list[tuple[str, str]] = []
    for table, trigger in _MAINTENANCE_TRIGGERS:
        exists = db.execute(
            text(
                """
                SELECT count(*)
                FROM pg_trigger trg
                JOIN pg_class cls ON cls.oid = trg.tgrelid
                JOIN pg_namespace ns ON ns.oid = cls.relnamespace
                WHERE ns.nspname = 'public'
                  AND cls.relname = :table
                  AND trg.tgname = :trigger
                  AND NOT trg.tgisinternal
                """
            ),
            {"table": table, "trigger": trigger},
        ).scalar()
        if not exists:
            continue
        qtable = _quoted_table(db, table)
        qtrigger = db.bind.dialect.identifier_preparer.quote_identifier(trigger)
        db.execute(text(f"ALTER TABLE public.{qtable} DISABLE TRIGGER {qtrigger}"))
        disabled.append((table, trigger))
    return disabled


def _restore_maintenance_triggers(db, disabled: list[tuple[str, str]]) -> None:
    for table, trigger in disabled:
        qtable = _quoted_table(db, table)
        qtrigger = db.bind.dialect.identifier_preparer.quote_identifier(trigger)
        db.execute(text(f"ALTER TABLE public.{qtable} ENABLE TRIGGER {qtrigger}"))
        state = db.execute(
            text(
                """
                SELECT trg.tgenabled
                FROM pg_trigger trg
                JOIN pg_class cls ON cls.oid = trg.tgrelid
                JOIN pg_namespace ns ON ns.oid = cls.relnamespace
                WHERE ns.nspname = 'public'
                  AND cls.relname = :table
                  AND trg.tgname = :trigger
                """
            ),
            {"table": table, "trigger": trigger},
        ).scalar()
        if state != "O":
            raise RuntimeError(f"immutable trigger {trigger} on {table} was not restored")


def _cascade_delete(db, table: str, pk_col: str, ids: list[int], plan: dict, visited: set):
    """Recursively delete ``table`` rows whose pk is in ``ids``, first clearing every
    referencing child per its FK delete rule. ``plan`` accumulates {table: rowcount}.
    ``users`` is refused as a delete target — credentials are never removed here."""
    if not ids:
        return
    if table == "users":
        raise RuntimeError("refusing to delete from users — credentials are never touched")

    guard = (table, tuple(sorted(ids)))
    if guard in visited:
        return
    visited.add(guard)

    for child_table, child_col, delete_rule in _referencing_fks(db, table, pk_col):
        if child_table == "users":
            # A user row referencing a patient (must not happen for patients, but
            # be defensive): never modify users.
            continue
        if delete_rule == "SET NULL" and _column_is_nullable(db, child_table, child_col):
            res = db.execute(
                text(
                    f'UPDATE "{child_table}" SET "{child_col}" = NULL '
                    f'WHERE "{child_col}" = ANY(:ids)'
                ),
                {"ids": ids},
            )
            if res.rowcount:
                plan[f"{child_table} (set null {child_col})"] = (
                    plan.get(f"{child_table} (set null {child_col})", 0) + res.rowcount
                )
            continue

        # CASCADE / NO ACTION / RESTRICT → delete the child rows depth-first.
        child_pk = _primary_key(db, child_table)
        if child_pk:
            child_ids = [
                r[0]
                for r in db.execute(
                    text(
                        f'SELECT "{child_pk}" FROM "{child_table}" WHERE "{child_col}" = ANY(:ids)'
                    ),
                    {"ids": ids},
                ).fetchall()
            ]
            _cascade_delete(db, child_table, child_pk, child_ids, plan, visited)
        else:
            # Child has no single-column PK (association table) — delete rows directly.
            res = db.execute(
                text(f'DELETE FROM "{child_table}" WHERE "{child_col}" = ANY(:ids)'),
                {"ids": ids},
            )
            if res.rowcount:
                plan[child_table] = plan.get(child_table, 0) + res.rowcount

    res = db.execute(
        text(f'DELETE FROM "{table}" WHERE "{pk_col}" = ANY(:ids)'),
        {"ids": ids},
    )
    if res.rowcount:
        plan[table] = plan.get(table, 0) + res.rowcount


# ----------------------------------------------------------------------------
# Target resolution + listing (names/phones live encrypted on users)
# ----------------------------------------------------------------------------
def _describe_patient(db, pid: int) -> str:
    """Human line for a patient id: decrypted name (via ORM), clinic, enrolled, plans."""
    from app.models.patient import Patient
    from app.models.user import User

    p = db.query(Patient).filter(Patient.id == pid).first()
    if p is None:
        return f"  id={pid}  <not found>"
    name = "—"
    if p.user_id:
        u = db.query(User).filter(User.id == p.user_id).first()
        if u and u.full_name:
            name = u.full_name
    plan_count = db.execute(
        text("SELECT count(*) FROM rehab_plans WHERE patient_id = :pid"), {"pid": pid}
    ).scalar()
    return (
        f"  id={p.id:<5} name={name!r:<28} clinic_id={p.clinic_id} "
        f"status={p.enrollment_status} enrolled={p.enrolled_at:%Y-%m-%d} plans={plan_count}"
    )


def _all_patient_ids(db) -> list[int]:
    return [r[0] for r in db.execute(text("SELECT id FROM patients ORDER BY id")).fetchall()]


def _resolve_targets(db, ids: list[int], names: list[str], phones: list[str]) -> set[int]:
    """Resolve explicit ids + name-hash + phone-hash lookups to a set of patient ids."""
    from app.models.patient import Patient

    targets: set[int] = set()
    for pid in ids:
        targets.add(pid)

    if names:
        name_hashes = [hash_field(n) for n in names]
        user_ids = [
            r[0]
            for r in db.execute(
                text("SELECT id FROM users WHERE full_name_hash = ANY(:h)"),
                {"h": name_hashes},
            ).fetchall()
        ]
        if user_ids:
            for r in db.query(Patient.id).filter(Patient.user_id.in_(user_ids)).all():
                targets.add(r[0])

    if phones:
        phone_hashes = [hash_field(p) for p in phones]
        user_ids = [
            r[0]
            for r in db.execute(
                text("SELECT id FROM users WHERE phone_hash = ANY(:h)"),
                {"h": phone_hashes},
            ).fetchall()
        ]
        if user_ids:
            for r in db.query(Patient.id).filter(Patient.user_id.in_(user_ids)).all():
                targets.add(r[0])

    # Keep only ids that actually exist.
    existing = set(_all_patient_ids(db))
    return {t for t in targets if t in existing}


# ----------------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(
        description="Purge specific patient records + their data graph."
    )
    parser.add_argument(
        "--id", action="append", type=int, default=[], help="Patient id to delete (repeatable)."
    )
    parser.add_argument(
        "--name",
        action="append",
        default=[],
        help="Exact linked user full_name to delete (repeatable).",
    )
    parser.add_argument(
        "--phone", action="append", default=[], help="Linked user phone to delete (repeatable)."
    )
    parser.add_argument(
        "--list", action="store_true", help="List every patient and exit (no deletion)."
    )
    parser.add_argument(
        "--apply", action="store_true", help="Commit the deletion (default: dry-run)."
    )
    parser.add_argument(
        "--orphan-refs",
        action="store_true",
        help="Remove rows in non-FK patient_id tables when the patient no longer exists.",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(message)s")

    # TARGET CHECK. The dry run is always permitted; only the committing path is
    # gated, and only in production. Nothing here previously asked which
    # deployment was about to lose patient records.
    from app.core.destructive_guard import (
        PRODUCTION_OVERRIDE_FLAG,
        ProductionDestructiveOperationRefused,
        guard_destructive_apply,
    )

    try:
        guard_destructive_apply(
            apply=bool(getattr(args, "apply", False)),
            script_name="purge_patients",
            override=PRODUCTION_OVERRIDE_FLAG in sys.argv,
        )
    except ProductionDestructiveOperationRefused as exc:
        print(str(exc))
        return 2

    db = MaintenanceSessionLocal()
    try:
        if args.list:
            ids = _all_patient_ids(db)
            print(f"=== {len(ids)} patient(s) in database ===")
            for pid in ids:
                print(_describe_patient(db, pid))
            return 0

        if not (args.id or args.name or args.phone or args.orphan_refs):
            print(
                "Nothing to do: pass --id/--name/--phone/--orphan-refs (or --list to see patients)."
            )
            return 2

        protected_users = _protected_user_ids(db)
        users_before = db.execute(text("SELECT count(*) FROM users")).scalar()

        targets = _resolve_targets(db, args.id, args.name, args.phone)
        if not targets and not args.orphan_refs:
            print("No matching patients found for the given --id/--name/--phone.")
            return 2

        # Hard-guard: drop any target whose linked user is a seeded account.
        from app.models.patient import Patient

        refused = []
        safe_targets = []
        for pid in sorted(targets):
            p = db.query(Patient).filter(Patient.id == pid).first()
            if p is not None and p.user_id in protected_users:
                refused.append(pid)
            else:
                safe_targets.append(pid)

        print("=== Patients targeted for deletion ===")
        for pid in safe_targets:
            print(_describe_patient(db, pid))
        for pid in refused:
            print(f"  id={pid}  REFUSED — linked to a seeded test account (credentials protected)")

        if not safe_targets and not args.orphan_refs:
            print("Nothing to delete after the seeded-account guard.")
            return 0

        plan: dict = {}
        visited: set = set()
        disabled_triggers = _suspend_maintenance_triggers(db)
        if safe_targets:
            # Rows with no declared FK must be removed before their parent. They
            # are otherwise invisible to PostgreSQL and to the FK walker.
            _delete_unconstrained_patient_refs(db, safe_targets, plan)
            _cascade_delete(db, PATIENTS_TABLE, PATIENTS_PK, safe_targets, plan, visited)
        if args.orphan_refs:
            _delete_orphan_patient_refs(db, plan)
        _restore_maintenance_triggers(db, disabled_triggers)

        orphan_counts = _count_orphan_patient_refs(db) if args.orphan_refs else {}
        if orphan_counts:
            db.rollback()
            print(f"ABORT: orphan patient references remain: {orphan_counts}; rolled back.")
            return 1

        # Post-condition: users untouched, seeded accounts intact.
        users_after = db.execute(text("SELECT count(*) FROM users")).scalar()
        still_protected = _protected_user_ids(db)
        if users_after != users_before:
            db.rollback()
            print(f"ABORT: users count changed {users_before} -> {users_after}; rolled back.")
            return 1
        if still_protected != protected_users:
            db.rollback()
            print("ABORT: a seeded account disappeared; rolled back.")
            return 1

        print("\n=== Rows affected (child tables first) ===")
        for tbl, cnt in sorted(plan.items()):
            print(f"  {tbl}: {cnt}")

        if args.apply:
            db.commit()
            print(
                f"\nAPPLIED. Deleted {len(safe_targets)} patient(s); users untouched ({users_after})."
            )
        else:
            db.rollback()
            print(
                f"\nDRY-RUN (rolled back). Re-run with --apply to delete "
                f"{len(safe_targets)} patient(s) and the rows listed above."
            )
        return 0
    except Exception as e:
        db.rollback()
        logger.error("purge_patients failed (rolled back): %s", e)
        raise
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
