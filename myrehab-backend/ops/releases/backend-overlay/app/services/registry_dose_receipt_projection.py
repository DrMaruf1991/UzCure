"""Backend-owned materialized projection of current Source3 dose review receipts.

Single source of truth remains PostgreSQL `audit_logs` evaluated against `exercise_library`
via `current_dose_reviews()`. This narrow service maintains `public.exercise_registry_dose_receipts`
so read-only direct-PostgreSQL engine roles (`uzcure_v4_registry_ro`) can read authoritative
receipts without ever receiving `SELECT` on `audit_logs`.

Guarantees & explicit limits:
  * Transactional writer: `sync_dose_receipt_projection_for_ids()` runs in the same transaction
    immediately after `registry_metadata_review._append()` (covering web doctor acceptance via
    `registry_review_actions._accept_metadata` and CLI accept/withdraw via `registry_metadata_review`).
    Handles both content-changing and no-op accept/withdraw (where `row.version` is unchanged).
  * Row mutation invalidation: any normal content write to `exercise_library` bumps `version`
    via `zz_registry_review_revision`, immediately invalidating the engine's join on
    `(exercise_id, row_id, registry_version)`.
  * Trigger-bypassed dose edits: caught at read time by engine `dose_sha256` validation.
  * Boot / operator reconciliation: `reconcile_dose_receipt_projection()` idempotently aligns
    `exercise_registry_dose_receipts` with `current_dose_reviews(conn, offerable_rows)` after
    verifying global RLS visibility on both `audit_logs` and `exercise_library` (fail-closed:
    never empties the projection table on a policy-filtered empty read).
  * Explicit limit (cached authority): external raw SQL mutations directly to `audit_logs`
    (bypassing `registry_metadata_review`) or trigger-bypassed edits to non-dose reviewed
    fields are NOT live-observed between reconciliations; run `--reconcile --apply` or boot
    reconciliation to restore exact equivalence after any external raw mutation.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
from types import SimpleNamespace
from typing import Any, Iterable, Mapping

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from app.models.exercise_library import REGISTRY_ROW_APPROVED
from app.services import registry_dose_review_export as export_mod
from app.services import registry_metadata_review as review
from app.services.registry_dose_review_binding import current_dose_reviews

TABLE_NAME = "exercise_registry_dose_receipts"
READONLY_ROLE_NAME = "uzcure_v4_registry_ro"
RECONCILE_LOCK_KEY = (1380271954, 60)

STATE_CONSISTENT = "consistent"
STATE_DRIFTED = "drifted"
STATE_MISSING = "missing"
STATE_UNVERIFIED = "unverified"

_PERMISSIVE_UNSET_CLINIC_PREFIX = (
    "((NULLIF(current_setting('app.clinic_id'::text, true), ''::text) IS NULL) OR ("
)
_STRICT_BYPASS_PREFIX = "((current_setting('app.bypass_rls'::text, true) = 'on'::text) OR ("
_EXACT_BYPASS_EXPRS = frozenset({
    "(current_setting('app.bypass_rls'::text, true) = 'on'::text)",
    "current_setting('app.bypass_rls'::text, true) = 'on'::text",
})


class ProjectionError(RuntimeError):
    """Base error for dose receipt projection maintenance or reconciliation."""


class ProjectionTableMissingError(ProjectionError):
    """Raised when `exercise_registry_dose_receipts` has not been created yet."""


class ProjectionVisibilityError(ProjectionError):
    """Raised when global RLS visibility on `audit_logs` or `exercise_library` cannot be verified."""


def _dialect_name(connection: Any) -> str:
    bind = connection.get_bind() if hasattr(connection, "get_bind") else getattr(connection, "engine", connection)
    return str(getattr(getattr(bind, "dialect", None), "name", "") or "")


def _projection_table_exists(connection: Any) -> bool:
    if _dialect_name(connection) == "postgresql":
        found = connection.execute(
            sa.text(
                "SELECT EXISTS ("
                "  SELECT 1 FROM pg_class c "
                "  JOIN pg_namespace n ON n.oid = c.relnamespace "
                "  WHERE n.nspname = current_schema() AND c.relname = :table_name"
                ")"
            ),
            {"table_name": TABLE_NAME},
        ).scalar()
        return bool(found)
    bind = connection.get_bind() if hasattr(connection, "get_bind") else connection
    return bool(sa.inspect(bind).has_table(TABLE_NAME))


def _projection_table(dialect: str) -> sa.TableClause:
    json_type = JSONB() if dialect == "postgresql" else sa.JSON(none_as_null=True)
    return sa.table(
        TABLE_NAME,
        sa.column("exercise_id", sa.Text()),
        sa.column("row_id", sa.Integer()),
        sa.column("registry_version", sa.Integer()),
        sa.column("audit_id", sa.BigInteger()),
        sa.column("review_id", sa.Text()),
        sa.column("source_contract", sa.Text()),
        sa.column("dose_sha256", sa.Text()),
        sa.column("dose_review", json_type),
        sa.column("projected_at", sa.DateTime(timezone=True)),
    )


def _outer_parens_span_whole(expr: str) -> bool:
    """Return True iff `expr` starts with '(' whose matching ')' is the very last character."""
    if len(expr) < 2 or expr[0] != "(" or expr[-1] != ")":
        return False
    depth = 0
    in_quote = False
    i = 0
    end = len(expr) - 1
    while i <= end:
        ch = expr[i]
        if ch == "'":
            if in_quote and i + 1 <= end and expr[i + 1] == "'":
                i += 2
                continue
            in_quote = not in_quote
        elif not in_quote:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    return i == end
                if depth < 0:
                    return False
        i += 1
    return False


def _policy_admits_global_visibility(qual: str | None) -> bool:
    """Return True only when a PostgreSQL policy expression provably admits all rows
    under ``app.clinic_id = ''`` AND ``app.bypass_rls = 'on'``.

    Requires balanced outer parentheses spanning the entire expression for OR-prefixed
    policies so a trailing ``AND (...)`` clause can never be misclassified as global.
    """
    if qual is None:
        return False
    normalized = " ".join(qual.split())
    if normalized.lower() == "true":
        return True
    if normalized in _EXACT_BYPASS_EXPRS:
        return True
    if not _outer_parens_span_whole(normalized):
        return False
    return normalized.startswith(_PERMISSIVE_UNSET_CLINIC_PREFIX) or normalized.startswith(
        _STRICT_BYPASS_PREFIX
    )


def _table_subject_to_rls(connection: Any, table_name: str) -> tuple[bool, bool]:
    """Return (exists, subject_to_rls) for `table_name` in current schema on PostgreSQL."""
    state = connection.execute(
        sa.text(
            """
            SELECT c.relrowsecurity,
                   c.relforcerowsecurity,
                   (SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user) AS privileged,
                   (pg_get_userbyid(c.relowner) = current_user) AS is_owner
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = current_schema() AND c.relname = :table_name
            """
        ),
        {"table_name": table_name},
    ).mappings().one_or_none()
    if state is None:
        return False, False
    subject = bool(state["relrowsecurity"]) and not (
        bool(state["privileged"])
        or (bool(state["is_owner"]) and not bool(state["relforcerowsecurity"]))
    )
    return True, subject


def _verify_table_global_rls_policies(connection: Any, table_name: str) -> None:
    policies = connection.execute(
        sa.text(
            """
            SELECT policyname, permissive, qual
            FROM pg_policies
            WHERE schemaname = current_schema()
              AND tablename = :table_name
              AND cmd IN ('ALL', 'SELECT')
              AND (
                  'public' = ANY(roles)
                  OR EXISTS (
                      SELECT 1
                      FROM unnest(roles) AS r
                      WHERE pg_has_role(current_user, r, 'MEMBER')
                  )
              )
            """
        ),
        {"table_name": table_name},
    ).mappings().all()
    permissive_pols = [p for p in policies if str(p["permissive"]).upper() == "PERMISSIVE"]
    restrictive_pols = [p for p in policies if str(p["permissive"]).upper() == "RESTRICTIVE"]
    if not any(_policy_admits_global_visibility(p["qual"]) for p in permissive_pols):
        raise ProjectionVisibilityError(f"{table_name.upper()}_RLS_VISIBILITY_UNVERIFIED")
    if any(not _policy_admits_global_visibility(p["qual"]) for p in restrictive_pols):
        raise ProjectionVisibilityError(f"{table_name.upper()}_RLS_VISIBILITY_UNVERIFIED")


@contextmanager
def _verified_global_visibility(connection: Any):
    """Verify global visibility on `audit_logs` and `exercise_library`, failing closed if RLS hides rows."""
    if _dialect_name(connection) != "postgresql":
        yield {
            "audit_visibility_verified": True,
            "registry_visibility_verified": True,
            "rls_bypass_applied": False,
        }
        return

    audit_exists, audit_rls = _table_subject_to_rls(connection, "audit_logs")
    if not audit_exists:
        raise ProjectionVisibilityError("AUDIT_LOGS_TABLE_MISSING")
    if audit_rls:
        _verify_table_global_rls_policies(connection, "audit_logs")

    reg_exists, reg_rls = _table_subject_to_rls(connection, "exercise_library")
    if not reg_exists:
        raise ProjectionVisibilityError("EXERCISE_LIBRARY_TABLE_MISSING")
    if reg_rls:
        _verify_table_global_rls_policies(connection, "exercise_library")

    if not (audit_rls or reg_rls):
        yield {
            "audit_visibility_verified": True,
            "registry_visibility_verified": True,
            "rls_bypass_applied": False,
        }
        return

    caller_clinic, caller_bypass = connection.execute(
        sa.text(
            "SELECT COALESCE(current_setting('app.clinic_id', true), ''), "
            "       COALESCE(current_setting('app.bypass_rls', true), '')"
        )
    ).one()
    try:
        effective_clinic, effective_bypass = connection.execute(
            sa.text(
                "SELECT pg_catalog.set_config('app.clinic_id', '', true), "
                "       pg_catalog.set_config('app.bypass_rls', 'on', true)"
            )
        ).one()
        if effective_clinic != "" or effective_bypass != "on":
            raise ProjectionVisibilityError("RLS_BYPASS_CONFIG_UNVERIFIED")
        yield {
            "audit_visibility_verified": True,
            "registry_visibility_verified": True,
            "rls_bypass_applied": True,
        }
    finally:
        try:
            connection.execute(
                sa.text(
                    "SELECT pg_catalog.set_config('app.clinic_id', :clinic, true), "
                    "       pg_catalog.set_config('app.bypass_rls', :bypass, true)"
                ),
                {"clinic": caller_clinic, "bypass": caller_bypass},
            )
        except Exception:
            # If the caller's PostgreSQL transaction is already aborted, transaction-local
            # settings are discarded on rollback; do not mask the original exception.
            pass


def _build_expected_record(row_obj: Any, receipt: Mapping[str, Any]) -> dict[str, Any]:
    exported_row = {
        "exercise_id": row_obj.exercise_id,
        **{field: getattr(row_obj, field) for field in export_mod.EXPORTED_DOSE_FIELDS},
    }
    envelope = export_mod.build_dose_review_export(
        exported_row,
        receipt,
        registry_version=row_obj.version,
    )
    return {
        "exercise_id": row_obj.exercise_id,
        "row_id": envelope["row_id"],
        "registry_version": envelope["registry_version"],
        "audit_id": envelope["audit_id"],
        "review_id": envelope["review_id"],
        "source_contract": envelope["source_contract"],
        "dose_sha256": envelope["dose_sha256"],
        "dose_review": envelope,
    }


def _record_signature(record: Mapping[str, Any]) -> str:
    dose_review = record["dose_review"]
    if isinstance(dose_review, str):
        dose_review = json.loads(dose_review)
    normalized = {
        "exercise_id": record["exercise_id"],
        "row_id": int(record["row_id"]),
        "registry_version": int(record["registry_version"]),
        "audit_id": int(record["audit_id"]),
        "review_id": str(record["review_id"]),
        "source_contract": str(record["source_contract"]),
        "dose_sha256": str(record["dose_sha256"]).strip(),
        "dose_review": dose_review,
    }
    return export_mod._canonical_json(normalized)


def _fetch_existing_projections(
    connection: Any,
    exercise_ids: list[str] | None = None,
) -> dict[str, dict[str, Any]]:
    dialect = _dialect_name(connection)
    proj = _projection_table(dialect)
    stmt = sa.select(
        proj.c.exercise_id,
        proj.c.row_id,
        proj.c.registry_version,
        proj.c.audit_id,
        proj.c.review_id,
        proj.c.source_contract,
        proj.c.dose_sha256,
        proj.c.dose_review,
    )
    if exercise_ids is not None:
        if not exercise_ids:
            return {}
        stmt = stmt.where(proj.c.exercise_id.in_(exercise_ids))
    return {row["exercise_id"]: dict(row) for row in connection.execute(stmt).mappings()}


def _upsert_projection_row(connection: Any, record: Mapping[str, Any]) -> None:
    dialect = _dialect_name(connection)
    if dialect == "postgresql":
        connection.execute(
            sa.text(
                """
                INSERT INTO exercise_registry_dose_receipts (
                    exercise_id, row_id, registry_version, audit_id,
                    review_id, source_contract, dose_sha256, dose_review, projected_at
                )
                VALUES (
                    :exercise_id, :row_id, :registry_version, :audit_id,
                    :review_id, :source_contract, :dose_sha256, CAST(:dose_review AS jsonb), now()
                )
                ON CONFLICT (exercise_id) DO UPDATE SET
                    row_id = EXCLUDED.row_id,
                    registry_version = EXCLUDED.registry_version,
                    audit_id = EXCLUDED.audit_id,
                    review_id = EXCLUDED.review_id,
                    source_contract = EXCLUDED.source_contract,
                    dose_sha256 = EXCLUDED.dose_sha256,
                    dose_review = EXCLUDED.dose_review,
                    projected_at = now()
                """
            ),
            {
                "exercise_id": record["exercise_id"],
                "row_id": record["row_id"],
                "registry_version": record["registry_version"],
                "audit_id": record["audit_id"],
                "review_id": record["review_id"],
                "source_contract": record["source_contract"],
                "dose_sha256": record["dose_sha256"],
                "dose_review": export_mod._canonical_json(record["dose_review"]),
            },
        )
        return

    proj = _projection_table(dialect)
    connection.execute(proj.delete().where(proj.c.exercise_id == record["exercise_id"]))
    connection.execute(
        proj.insert().values(
            exercise_id=record["exercise_id"],
            row_id=record["row_id"],
            registry_version=record["registry_version"],
            audit_id=record["audit_id"],
            review_id=record["review_id"],
            source_contract=record["source_contract"],
            dose_sha256=record["dose_sha256"],
            dose_review=record["dose_review"],
        )
    )


def _delete_projection_ids(connection: Any, exercise_ids: list[str]) -> int:
    if not exercise_ids:
        return 0
    proj = _projection_table(_dialect_name(connection))
    result = connection.execute(proj.delete().where(proj.c.exercise_id.in_(exercise_ids)))
    return int(result.rowcount or 0)


def _compute_expected_for_rows(connection: Any, rows: list[Any]) -> dict[str, dict[str, Any]]:
    offerable = [
        row for row in rows
        if getattr(row, "is_active", None) is True
        and getattr(row, "approval_status", None) == REGISTRY_ROW_APPROVED
    ]
    if not offerable:
        return {}
    by_id = {row.exercise_id: row for row in offerable}
    receipts = current_dose_reviews(connection, offerable)
    expected: dict[str, dict[str, Any]] = {}
    for eid, receipt in sorted(receipts.items()):
        row = by_id.get(eid)
        if row is None:
            continue
        expected[eid] = _build_expected_record(row, receipt)
    return expected


def acquire_projection_writer_lock(connection: Any) -> None:
    """Acquire the shared transaction advisory lock that serializes per-exercise writers
    against full reconciliation (`reconcile_dose_receipt_projection(apply=True)`).

    Concurrent accept/withdraw transactions on distinct exercises proceed in parallel
    (SHARED); full reconciliation takes the matching EXCLUSIVE lock before reading or
    writing, preventing stale authority publication after a later commit.
    """
    if _dialect_name(connection) == "postgresql":
        connection.execute(
            sa.text("SELECT pg_advisory_xact_lock_shared(:k1, :k2)"),
            {"k1": RECONCILE_LOCK_KEY[0], "k2": RECONCILE_LOCK_KEY[1]},
        )


def sync_dose_receipt_projection_for_ids(
    connection: Any,
    exercise_ids: Iterable[str],
) -> dict[str, Any]:
    """Maintain `exercise_registry_dose_receipts` for `exercise_ids` in the caller's transaction.

    Always derives state from `current_dose_reviews(connection, ...)` — never from request
    payloads. If the table does not exist (pre-v1260 test database), returns `table_present=False`
    without error. When the table exists, fails closed on any visibility or write error.
    """
    if not _projection_table_exists(connection):
        return {"table_present": False, "upserted": 0, "deleted": 0, "unchanged": 0}

    ids = sorted({eid for eid in exercise_ids if isinstance(eid, str) and eid and eid == eid.strip()})
    if not ids:
        return {"table_present": True, "upserted": 0, "deleted": 0, "unchanged": 0}

    acquire_projection_writer_lock(connection)
    table = review._table()
    with _verified_global_visibility(connection):
        stored_rows = [
            SimpleNamespace(**row)
            for row in connection.execute(
                sa.select(*table.c).where(table.c.exercise_id.in_(ids))
            ).mappings()
        ]
        expected = _compute_expected_for_rows(connection, stored_rows)
        existing = _fetch_existing_projections(connection, ids)

    upserted = 0
    unchanged = 0
    to_delete: list[str] = []
    for eid in ids:
        target = expected.get(eid)
        current = existing.get(eid)
        if target is None:
            if current is not None:
                to_delete.append(eid)
        elif current is not None and _record_signature(current) == _record_signature(target):
            unchanged += 1
        else:
            _upsert_projection_row(connection, target)
            upserted += 1

    deleted = _delete_projection_ids(connection, to_delete)
    return {
        "table_present": True,
        "upserted": upserted,
        "deleted": deleted,
        "unchanged": unchanged,
    }


def reconcile_dose_receipt_projection(
    connection: Any,
    *,
    apply: bool = True,
) -> dict[str, Any]:
    """Idempotently align `exercise_registry_dose_receipts` with `current_dose_reviews()`.

    Verifies global RLS visibility on `audit_logs` and `exercise_library` BEFORE reading or
    writing, refusing to modify or empty the table if visibility cannot be proved.
    """
    if not _projection_table_exists(connection):
        raise ProjectionTableMissingError(
            "Table public.exercise_registry_dose_receipts does not exist (apply v1260 first)"
        )

    if apply and _dialect_name(connection) == "postgresql":
        connection.execute(
            sa.text("SELECT pg_advisory_xact_lock(:k1, :k2)"),
            {"k1": RECONCILE_LOCK_KEY[0], "k2": RECONCILE_LOCK_KEY[1]},
        )

    table = review._table()
    with _verified_global_visibility(connection) as vis:
        offerable_rows = [
            SimpleNamespace(**row)
            for row in connection.execute(
                sa.select(*table.c).where(
                    table.c.is_active.is_(True),
                    table.c.approval_status == REGISTRY_ROW_APPROVED,
                ).order_by(table.c.exercise_id)
            ).mappings()
        ]
        expected = _compute_expected_for_rows(connection, offerable_rows)
        existing = _fetch_existing_projections(connection, None)

    missing_ids = sorted(set(expected) - set(existing))
    extra_ids = sorted(set(existing) - set(expected))
    mismatched_ids = sorted(
        eid for eid in (set(expected) & set(existing))
        if _record_signature(existing[eid]) != _record_signature(expected[eid])
    )
    unchanged_count = len(set(expected) & set(existing)) - len(mismatched_ids)

    inserted = 0
    updated = 0
    deleted = 0
    if apply:
        for eid in missing_ids:
            _upsert_projection_row(connection, expected[eid])
            inserted += 1
        for eid in mismatched_ids:
            _upsert_projection_row(connection, expected[eid])
            updated += 1
        deleted = _delete_projection_ids(connection, extra_ids)

    consistent_after = True if apply else (not missing_ids and not extra_ids and not mismatched_ids)
    return {
        "applied": apply,
        "state": STATE_CONSISTENT if consistent_after else STATE_DRIFTED,
        "offerable_rows": len(offerable_rows),
        "expected_count": len(expected),
        "projected_count": len(expected) if apply else len(existing),
        "inserted": inserted,
        "updated": updated,
        "deleted": deleted,
        "unchanged": unchanged_count,
        "missing_count": 0 if apply else len(missing_ids),
        "extra_count": 0 if apply else len(extra_ids),
        "mismatched_count": 0 if apply else len(mismatched_ids),
        "audit_visibility_verified": vis["audit_visibility_verified"],
        "registry_visibility_verified": vis["registry_visibility_verified"],
        "rls_bypass_applied": vis["rls_bypass_applied"],
    }


def _readonly_role_privilege_proof(connection: Any) -> dict[str, Any]:
    if _dialect_name(connection) != "postgresql":
        return {
            "ro_role_present": False,
            "ro_select_granted": None,
            "ro_audit_logs_denied": None,
        }
    exists = bool(
        connection.execute(
            sa.text("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :role)"),
            {"role": READONLY_ROLE_NAME},
        ).scalar()
    )
    if not exists:
        return {
            "ro_role_present": False,
            "ro_select_granted": None,
            "ro_audit_logs_denied": None,
        }
    can_select_proj = bool(
        connection.execute(
            sa.text(
                "SELECT has_table_privilege(:role, 'public.exercise_registry_dose_receipts', 'SELECT')"
            ),
            {"role": READONLY_ROLE_NAME},
        ).scalar()
    )
    can_select_audit = bool(
        connection.execute(
            sa.text("SELECT has_table_privilege(:role, 'public.audit_logs', 'SELECT')"),
            {"role": READONLY_ROLE_NAME},
        ).scalar()
    )
    return {
        "ro_role_present": True,
        "ro_select_granted": can_select_proj,
        "ro_audit_logs_denied": not can_select_audit,
    }


def dose_receipt_projection_health_summary(connection: Any) -> dict[str, Any]:
    """Bounded O(1) metadata-only readiness summary for authorized internal `/health/ready` probes.

    Unlike `dose_receipt_projection_readiness()`, this NEVER scans `exercise_library` or
    `audit_logs` per HTTP request: it checks projection table presence, catalog-only RLS
    visibility, least-privilege role grants (`uzcure_v4_registry_ro`), and projection row count.
    For full drift comparison against `audit_logs`, run `--check [--strict]`.
    """
    if not _projection_table_exists(connection):
        return {
            "mode": "metadata_only",
            "state": STATE_MISSING,
            "table_present": False,
            "audit_visibility_verified": False,
            "registry_visibility_verified": False,
            "projected_count": None,
            "ro_role_present": False,
            "ro_select_granted": None,
            "ro_audit_logs_denied": None,
        }
    ro_proof = _readonly_role_privilege_proof(connection)
    try:
        with _verified_global_visibility(connection) as vis:
            proj = _projection_table(_dialect_name(connection))
            projected_count = int(
                connection.execute(sa.select(sa.func.count()).select_from(proj)).scalar() or 0
            )
    except ProjectionVisibilityError as exc:
        return {
            "mode": "metadata_only",
            "state": STATE_UNVERIFIED,
            "reason": str(exc),
            "table_present": True,
            "audit_visibility_verified": False,
            "registry_visibility_verified": False,
            "projected_count": None,
            **ro_proof,
        }
    state = STATE_CONSISTENT
    if ro_proof["ro_role_present"] and (
        not ro_proof["ro_select_granted"] or not ro_proof["ro_audit_logs_denied"]
    ):
        state = STATE_DRIFTED
    return {
        "mode": "metadata_only",
        "state": state,
        "table_present": True,
        "audit_visibility_verified": vis["audit_visibility_verified"],
        "registry_visibility_verified": vis["registry_visibility_verified"],
        "projected_count": projected_count,
        **ro_proof,
    }


def dose_receipt_projection_readiness(connection: Any) -> dict[str, Any]:
    """Read-only readiness proof for `exercise_registry_dose_receipts`."""
    if not _projection_table_exists(connection):
        return {
            "state": STATE_MISSING,
            "table_present": False,
            "audit_visibility_verified": False,
            "registry_visibility_verified": False,
            "expected_count": None,
            "projected_count": None,
            "missing_count": None,
            "extra_count": None,
            "mismatched_count": None,
            "ro_role_present": False,
            "ro_select_granted": None,
            "ro_audit_logs_denied": None,
        }
    ro_proof = _readonly_role_privilege_proof(connection)
    try:
        report = reconcile_dose_receipt_projection(connection, apply=False)
    except ProjectionVisibilityError as exc:
        return {
            "state": STATE_UNVERIFIED,
            "reason": str(exc),
            "table_present": True,
            "audit_visibility_verified": False,
            "registry_visibility_verified": False,
            "expected_count": None,
            "projected_count": None,
            "missing_count": None,
            "extra_count": None,
            "mismatched_count": None,
            **ro_proof,
        }
    state = report["state"]
    if ro_proof["ro_role_present"] and (
        not ro_proof["ro_select_granted"] or not ro_proof["ro_audit_logs_denied"]
    ):
        state = STATE_DRIFTED
    return {
        "state": state,
        "table_present": True,
        "audit_visibility_verified": report["audit_visibility_verified"],
        "registry_visibility_verified": report["registry_visibility_verified"],
        "expected_count": report["expected_count"],
        "projected_count": report["projected_count"],
        "missing_count": report["missing_count"],
        "extra_count": report["extra_count"],
        "mismatched_count": report["mismatched_count"],
        **ro_proof,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="Read-only readiness and drift proof")
    mode.add_argument("--reconcile", action="store_true", help="Reconcile projection table from audit_logs")
    parser.add_argument("--apply", action="store_true", help="Apply writes in --reconcile mode (dry-run without)")
    parser.add_argument("--strict", action="store_true", help="Exit 3 unless state is consistent")
    args = parser.parse_args(argv)

    from app.db.database import engine

    if args.check:
        with engine.connect() as conn:
            if _dialect_name(conn) == "postgresql":
                conn.execute(sa.text("SET TRANSACTION READ ONLY"))
            proof = dose_receipt_projection_readiness(conn)
            conn.rollback()
        print(json.dumps({"dose_receipt_projection": proof}, sort_keys=True))
        return 3 if args.strict and proof["state"] != STATE_CONSISTENT else 0

    if args.apply:
        with engine.begin() as conn:
            report = reconcile_dose_receipt_projection(conn, apply=True)
        print(json.dumps({"dose_receipt_projection": report}, sort_keys=True))
        return 0

    with engine.connect() as conn:
        if _dialect_name(conn) == "postgresql":
            conn.execute(sa.text("SET TRANSACTION READ ONLY"))
        report = reconcile_dose_receipt_projection(conn, apply=False)
        conn.rollback()
    print(json.dumps({"dose_receipt_projection": report}, sort_keys=True))
    return 3 if args.strict and report["state"] != STATE_CONSISTENT else 0


if __name__ == "__main__":
    raise SystemExit(main())
