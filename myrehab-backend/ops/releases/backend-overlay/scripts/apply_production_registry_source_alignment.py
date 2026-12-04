"""SUPERSEDED (pre-v1259 historical tool): Production-only, source-hash-pinned dosage_ranges alignment CLI.

SUPERSEDED NOTICE (2026-11-29):
  The pinned `alignment_v3` manifests (A=1,341 + B=118 = 1,459 rows) target pre-v1259
  production state and are SUPERSEDED by live `v1259_clinical_exercise_knowledge_v2`.
  Do NOT force-rebase or apply these pre-v1259 manifests against post-v1259 production;
  pinned manifest bytes are preserved unchanged as historical evidence and this CLI
  continues to fail closed on drifted row context.

Source-preserving alignment to the hash-pinned clinical metadata CSV ONLY —
never physician review or clinical approval (``clinical_approval: false``).

Safety guards:
- Default mode is ``--check`` (read-only transaction, zero locks, zero writes).
- Writes require explicit ``--apply`` (or ``--rollback`` to restore exact
  ``dosage_ranges`` ``before`` values from PostgreSQL ``audit_logs`` receipts)
  AND an explicit ``--receipt PATH``.
- Target database MUST be named ``myrehab`` (verified both from ``DATABASE_URL``
  and live ``SELECT current_database(), current_schema()`` == ``('myrehab', 'public')``).
- Process environment MUST be verified production:
  ``DEPLOYMENT_CLASS == "production"`` AND ``ENVIRONMENT == "production"``.
- Refuses staging/preview/test/dev hosts and arbitrary manifest paths.
- Receipt lifecycle is strictly truthful across COMMIT boundaries:
  1. Preflight atomically reserves ``--receipt`` via ``O_CREAT | O_EXCL`` with
     ``commit_status: "reserved_not_committed", committed: false`` BEFORE DB locks.
  2. Immediately before ``COMMIT``, receipt transitions to
     ``commit_status: "commit_in_progress", committed: null``.
  3. After ``COMMIT`` succeeds, receipt is atomically replaced with
     ``commit_status: "committed", committed: true``.
  4. On any pre-commit failure or definitive PostgreSQL server-side COMMIT
     rejection (non-connection SQLSTATE), receipt is atomically replaced with
     ``commit_status: "failed_rolled_back", committed: false, total_written: 0``.
  5. On an ambiguous transport/connection failure during ``COMMIT`` where server
     outcome cannot be determined, receipt is atomically replaced with
     ``commit_status: "unknown", committed: null, total_written: null`` (exit 3).
- Rollback semantics are strictly fail-closed: any post-alignment foreign edit
  or audited admin/review event on any target row refuses whole-scope rollback
  with zero writes rather than overwriting later work.

Exit codes:
  0  Success (JSON report on stdout)
  1  Definitive operational / DB error or post-commit receipt I/O error (JSON on stderr)
  2  Precondition / guard / CLI refusal (JSON on stderr; zero DB writes)
  3  Ambiguous COMMIT outcome (JSON on stderr; verify live DB with --check before retry)

Usage:
  python scripts/apply_production_registry_source_alignment.py                  # --check scope A (default)
  python scripts/apply_production_registry_source_alignment.py --scope AB       # --check scopes A+B
  python scripts/apply_production_registry_source_alignment.py --scope A --apply --receipt /path/to/receipt.json
  python scripts/apply_production_registry_source_alignment.py --scope A --rollback --receipt /path/to/rollback_receipt.json
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import uuid
from pathlib import Path
from typing import Any, Mapping, Sequence

import sqlalchemy as sa
from sqlalchemy.engine import URL, make_url

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.deployment_class import deployment_class  # noqa: E402
from app.services.registry_source_alignment import (  # noqa: E402
    ALIGNMENT_LABEL,
    CONTRACT,
    DEFAULT_LOCK_TIMEOUT_MS,
    DEFAULT_OPERATION_DEADLINE_MS,
    DEFAULT_STATEMENT_TIMEOUT_MS,
    MAX_PG_TIMEOUT_MS,
    AlignmentRefused,
    execute_scopes,
)

REQUIRED_DATABASE_NAME = "myrehab"
REQUIRED_SCHEMA_NAME = "public"
FORBIDDEN_HOST_MARKERS: tuple[str, ...] = ("staging", "stage", "preview", "test", "dev")
SCOPE_MAP: dict[str, tuple[str, ...]] = {
    "A": ("A",),
    "B": ("B",),
    "AB": ("A", "B"),
}

_AMBIGUOUS_SHUTDOWN_PGCODES: frozenset[str] = frozenset({"57P01", "57P02", "57P03"})
_URL_CRED_RE = re.compile(r"(postgresql(?:\+\w+)?://[^:\s/@]+:)([^@\s]+)(@)", re.IGNORECASE)


class CliExecutionError(RuntimeError):
    """Structured CLI error carrying truthful commit state and exit code for JSON stderr output."""

    def __init__(
        self,
        message: str,
        *,
        exit_code: int,
        status: str,
        commit_status: str,
        committed: bool | None,
        error_type: str,
        pgcode: str | None = None,
        receipt_path: str | None = None,
        report: Mapping[str, Any] | None = None,
    ):
        super().__init__(message)
        self.exit_code = exit_code
        self.status = status
        self.commit_status = commit_status
        self.committed = committed
        self.error_type = error_type
        self.pgcode = pgcode
        self.receipt_path = receipt_path
        self.report = dict(report) if report is not None else None


def _sanitize_message(text: str, secrets: Sequence[str] = ()) -> str:
    clean = _URL_CRED_RE.sub(r"\1***\3", str(text))
    for secret in secrets:
        if secret:
            clean = clean.replace(secret, "***")
    return clean


def _extract_pgcode(exc: BaseException) -> str | None:
    for candidate in (exc, getattr(exc, "orig", None), getattr(exc, "__cause__", None)):
        if candidate is None:
            continue
        code = getattr(candidate, "pgcode", None) or getattr(candidate, "sqlstate", None)
        if isinstance(code, str) and len(code) == 5:
            return code
    return None


def _is_definitive_server_rollback(exc: BaseException) -> bool:
    """Return True only when PostgreSQL returned a definitive non-connection SQLSTATE error."""
    pgcode = _extract_pgcode(exc)
    if not pgcode:
        return False
    if pgcode.startswith("08") or pgcode in _AMBIGUOUS_SHUTDOWN_PGCODES:
        return False
    return True


def _validate_timeout_ms(name: str, value: Any) -> int:
    if type(value) is not int or value < 1 or value > MAX_PG_TIMEOUT_MS:
        raise AlignmentRefused(f"INVALID_{name.upper()}:{value!r}")
    return value


def verify_production_environment(environ: Mapping[str, str] | None = None) -> None:
    """Refuse execution unless both DEPLOYMENT_CLASS and ENVIRONMENT are exactly 'production'."""
    env = os.environ if environ is None else environ
    declared_class = deployment_class(env.get("DEPLOYMENT_CLASS"))
    if declared_class != "production":
        raise AlignmentRefused(
            f"PRODUCTION_DEPLOYMENT_CLASS_REQUIRED: DEPLOYMENT_CLASS={env.get('DEPLOYMENT_CLASS')!r}"
        )
    declared_env = (env.get("ENVIRONMENT") or "").strip()
    if declared_env != "production":
        raise AlignmentRefused(
            f"PRODUCTION_ENVIRONMENT_REQUIRED: ENVIRONMENT={env.get('ENVIRONMENT')!r}"
        )


def verify_production_database_url(database_url: str | None) -> URL:
    """Refuse any DATABASE_URL that is not PostgreSQL targeting database 'myrehab'."""
    if not database_url or not database_url.strip():
        raise AlignmentRefused("DATABASE_URL_MISSING")
    try:
        url = make_url(database_url.strip())
    except Exception as exc:  # noqa: BLE001
        raise AlignmentRefused("DATABASE_URL_INVALID") from exc
    if not url.drivername.startswith("postgresql"):
        raise AlignmentRefused(f"POSTGRESQL_URL_REQUIRED:{url.drivername}")
    if url.database != REQUIRED_DATABASE_NAME:
        raise AlignmentRefused(
            f"PRODUCTION_DATABASE_MYREHAB_REQUIRED: got database={url.database!r}"
        )
    host = (url.host or "").lower()
    if not host:
        raise AlignmentRefused("DATABASE_HOST_MISSING")
    if any(marker in host for marker in FORBIDDEN_HOST_MARKERS):
        raise AlignmentRefused(f"NON_PRODUCTION_HOST_REFUSED:{host}")
    return url


def verify_live_database_identity(connection: Any) -> tuple[str, str]:
    """Verify inside the live PostgreSQL session that current_database() == 'myrehab' and schema == 'public'."""
    current_db, current_schema = connection.execute(
        sa.text("SELECT current_database(), current_schema()")
    ).one()
    if current_db != REQUIRED_DATABASE_NAME:
        raise AlignmentRefused(
            f"LIVE_DATABASE_MISMATCH: expected {REQUIRED_DATABASE_NAME!r}, got {current_db!r}"
        )
    if current_schema != REQUIRED_SCHEMA_NAME:
        raise AlignmentRefused(
            f"LIVE_SCHEMA_MISMATCH: expected {REQUIRED_SCHEMA_NAME!r}, got {current_schema!r}"
        )
    return str(current_db), str(current_schema)


def _fsync_parent_dir(path: Path) -> None:
    """Best-effort fsync of parent directory on POSIX systems."""
    if not hasattr(os, "O_DIRECTORY"):
        return
    try:
        dir_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass


def _reserve_receipt(path: Path, payload: Mapping[str, Any]) -> None:
    """Atomically reserve an exclusive owner-readable-only receipt file BEFORE DB locks."""
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        fd = os.open(path, flags, 0o600)
    except FileExistsError as exc:
        raise AlignmentRefused(f"RECEIPT_ALREADY_EXISTS:{path}") from exc
    except OSError as exc:
        raise AlignmentRefused(f"RECEIPT_RESERVATION_FAILED:{path}:{exc}") from exc

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        _fsync_parent_dir(path)
    except OSError as exc:
        raise AlignmentRefused(f"RECEIPT_RESERVATION_WRITE_FAILED:{path}:{exc}") from exc


def _atomic_update_receipt(path: Path, payload: Mapping[str, Any]) -> None:
    """Atomically replace a previously reserved receipt file via same-directory temp + os.replace."""
    path = Path(path)
    tmp_path = path.parent / f".{path.name}.tmp.{os.getpid()}.{uuid.uuid4().hex[:8]}"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    fd = os.open(tmp_path, flags, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
        _fsync_parent_dir(path)
    except BaseException:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Production-only, hash-pinned dosage_ranges source alignment "
            "(default --check performs zero writes; clinical_approval=false)."
        )
    )
    modes = parser.add_mutually_exclusive_group(required=False)
    modes.add_argument(
        "--check",
        action="store_true",
        help="Read-only preflight and drift check (default; no locks, no writes).",
    )
    modes.add_argument(
        "--apply",
        action="store_true",
        help="Explicitly apply pinned alignment inside one locked PostgreSQL transaction (requires --receipt).",
    )
    modes.add_argument(
        "--rollback",
        action="store_true",
        help="Explicitly roll back applied rows using PostgreSQL audit_logs receipts (requires --receipt).",
    )
    parser.add_argument(
        "--scope",
        choices=("A", "B", "AB"),
        default="A",
        help="Pinned alignment scope: A (1,341 mounted-matched, default), B (118 missing-mounted), or AB (all 1,459).",
    )
    parser.add_argument(
        "--receipt",
        type=Path,
        default=None,
        help="Exclusive output path for a truthful execution receipt (REQUIRED for --apply and --rollback).",
    )
    parser.add_argument(
        "--lock-timeout-ms",
        type=int,
        default=DEFAULT_LOCK_TIMEOUT_MS,
        help=f"PostgreSQL lock_timeout in milliseconds (default {DEFAULT_LOCK_TIMEOUT_MS}).",
    )
    parser.add_argument(
        "--statement-timeout-ms",
        type=int,
        default=DEFAULT_STATEMENT_TIMEOUT_MS,
        help=f"PostgreSQL per-statement timeout in milliseconds (default {DEFAULT_STATEMENT_TIMEOUT_MS}).",
    )
    parser.add_argument(
        "--operation-deadline-ms",
        type=int,
        default=DEFAULT_OPERATION_DEADLINE_MS,
        help=f"Total bounded operation deadline in milliseconds (default {DEFAULT_OPERATION_DEADLINE_MS}).",
    )
    return parser


def run_cli(argv: Sequence[str] | None = None, *, environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    env = os.environ if environ is None else environ
    args = build_parser().parse_args(argv)
    mode = "apply" if args.apply else "rollback" if args.rollback else "check"

    lock_timeout_ms = _validate_timeout_ms("lock_timeout_ms", args.lock_timeout_ms)
    statement_timeout_ms = _validate_timeout_ms("statement_timeout_ms", args.statement_timeout_ms)
    operation_deadline_ms = _validate_timeout_ms("operation_deadline_ms", args.operation_deadline_ms)

    verify_production_environment(env)
    raw_db_url = env.get("DATABASE_URL")
    url = verify_production_database_url(raw_db_url)
    secrets = tuple(s for s in (url.password, raw_db_url) if s)

    if mode in ("apply", "rollback") and args.receipt is None:
        raise AlignmentRefused("RECEIPT_REQUIRED_FOR_WRITE_MODE")

    scopes = SCOPE_MAP[args.scope]
    started_at = dt.datetime.now(dt.timezone.utc).isoformat()
    receipt_path: Path | None = Path(args.receipt) if args.receipt is not None else None

    base_envelope: dict[str, Any] = {
        "contract": CONTRACT,
        "label": ALIGNMENT_LABEL,
        "clinical_approval": False,
        "mode": mode,
        "scopes": list(scopes),
        "environment_verified": "production",
        "started_at": started_at,
    }

    # Atomic preflight reservation of the receipt file BEFORE opening DB transactions/locks.
    if receipt_path is not None:
        _reserve_receipt(
            receipt_path,
            {
                **base_envelope,
                "commit_status": "reserved_not_committed",
                "committed": False,
                "total_written": 0,
            },
        )

    def _safe_update_receipt(payload: Mapping[str, Any]) -> None:
        if receipt_path is None:
            return
        try:
            _atomic_update_receipt(receipt_path, payload)
        except OSError:
            pass

    connect_args: dict[str, Any] = {}
    sslmode = (env.get("DB_SSLMODE") or "").strip()
    if sslmode:
        connect_args["sslmode"] = sslmode

    engine = sa.create_engine(url, connect_args=connect_args, isolation_level="READ COMMITTED")
    try:
        try:
            conn_cm = engine.connect()
            conn = conn_cm.__enter__()
        except Exception as exc:  # noqa: BLE001
            err_msg = _sanitize_message(str(exc), secrets)
            pgcode = _extract_pgcode(exc)
            _safe_update_receipt(
                {
                    **base_envelope,
                    "commit_status": "failed_rolled_back",
                    "committed": False,
                    "total_written": 0,
                    "error_type": type(exc).__name__,
                    "pgcode": pgcode,
                    "error": err_msg,
                    "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                }
            )
            raise CliExecutionError(
                err_msg,
                exit_code=1,
                status="error",
                commit_status="failed_rolled_back",
                committed=False,
                error_type=type(exc).__name__,
                pgcode=pgcode,
                receipt_path=str(receipt_path) if receipt_path else None,
            ) from exc

        try:
            tx = conn.begin()
            if mode == "check":
                try:
                    # Enforce read-only transaction FIRST, then verify live DB/schema identity
                    # before inspecting any table.
                    conn.execute(sa.text("SET TRANSACTION READ ONLY"))
                    current_db, current_schema = verify_live_database_identity(conn)
                    result = execute_scopes(
                        conn,
                        scopes,
                        mode="check",
                        check_jobs=True,
                        schema=REQUIRED_SCHEMA_NAME,
                        lock_timeout_ms=lock_timeout_ms,
                        statement_timeout_ms=statement_timeout_ms,
                        operation_deadline_ms=operation_deadline_ms,
                        already_read_only=True,
                    )
                    finished_at = dt.datetime.now(dt.timezone.utc).isoformat()
                    report = {
                        **base_envelope,
                        "database": current_db,
                        "schema": current_schema,
                        "commit_status": "read_only_check",
                        "committed": False,
                        "timestamp": finished_at,
                        "finished_at": finished_at,
                        **result,
                    }
                    if receipt_path is not None:
                        _atomic_update_receipt(receipt_path, report)
                    tx.rollback()
                    return report
                except AlignmentRefused as exc:
                    tx.rollback()
                    _safe_update_receipt(
                        {
                            **base_envelope,
                            "commit_status": "failed_rolled_back",
                            "committed": False,
                            "total_written": 0,
                            "error_type": type(exc).__name__,
                            "error": _sanitize_message(str(exc), secrets),
                            "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                        }
                    )
                    raise
                except Exception as exc:  # noqa: BLE001
                    try:
                        tx.rollback()
                    except Exception:  # noqa: BLE001
                        pass
                    err_msg = _sanitize_message(str(exc), secrets)
                    pgcode = _extract_pgcode(exc)
                    _safe_update_receipt(
                        {
                            **base_envelope,
                            "commit_status": "failed_rolled_back",
                            "committed": False,
                            "total_written": 0,
                            "error_type": type(exc).__name__,
                            "pgcode": pgcode,
                            "error": err_msg,
                            "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                        }
                    )
                    raise CliExecutionError(
                        err_msg,
                        exit_code=1,
                        status="error",
                        commit_status="failed_rolled_back",
                        committed=False,
                        error_type=type(exc).__name__,
                        pgcode=pgcode,
                        receipt_path=str(receipt_path) if receipt_path else None,
                    ) from exc

            # Write modes ('apply' or 'rollback'):
            # Stage 1: Verify live DB identity and execute locked changes inside transaction.
            try:
                current_db, current_schema = verify_live_database_identity(conn)
                result = execute_scopes(
                    conn,
                    scopes,
                    mode=mode,
                    check_jobs=True,
                    schema=REQUIRED_SCHEMA_NAME,
                    lock_timeout_ms=lock_timeout_ms,
                    statement_timeout_ms=statement_timeout_ms,
                    operation_deadline_ms=operation_deadline_ms,
                )
            except AlignmentRefused as exc:
                tx.rollback()
                _safe_update_receipt(
                    {
                        **base_envelope,
                        "commit_status": "failed_rolled_back",
                        "committed": False,
                        "total_written": 0,
                        "error_type": type(exc).__name__,
                        "error": _sanitize_message(str(exc), secrets),
                        "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                    }
                )
                raise
            except Exception as exc:  # noqa: BLE001
                try:
                    tx.rollback()
                except Exception:  # noqa: BLE001
                    pass
                err_msg = _sanitize_message(str(exc), secrets)
                pgcode = _extract_pgcode(exc)
                _safe_update_receipt(
                    {
                        **base_envelope,
                        "commit_status": "failed_rolled_back",
                        "committed": False,
                        "total_written": 0,
                        "error_type": type(exc).__name__,
                        "pgcode": pgcode,
                        "error": err_msg,
                        "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                    }
                )
                raise CliExecutionError(
                    err_msg,
                    exit_code=1,
                    status="error",
                    commit_status="failed_rolled_back",
                    committed=False,
                    error_type=type(exc).__name__,
                    pgcode=pgcode,
                    receipt_path=str(receipt_path) if receipt_path else None,
                ) from exc

            # Stage 2: Mark receipt explicitly as commit_in_progress (NEVER committed!) before COMMIT.
            staged_written = int(result["total_written"])
            assert receipt_path is not None
            try:
                _atomic_update_receipt(
                    receipt_path,
                    {
                        **base_envelope,
                        "database": current_db,
                        "schema": current_schema,
                        "commit_status": "commit_in_progress",
                        "committed": None,
                        "total_written": None,
                        "staged_written": staged_written,
                        "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(),
                    },
                )
            except OSError as exc:
                tx.rollback()
                raise AlignmentRefused(f"RECEIPT_PRE_COMMIT_WRITE_FAILED:{receipt_path}:{exc}") from exc

            # Stage 3: Execute PostgreSQL COMMIT and differentiate definitive rollback vs unknown outcome.
            try:
                tx.commit()
            except Exception as exc:  # noqa: BLE001
                err_msg = _sanitize_message(str(exc), secrets)
                pgcode = _extract_pgcode(exc)
                definitive = _is_definitive_server_rollback(exc)
                try:
                    tx.rollback()
                except Exception:  # noqa: BLE001
                    pass
                finished_at = dt.datetime.now(dt.timezone.utc).isoformat()
                if definitive:
                    _safe_update_receipt(
                        {
                            **base_envelope,
                            "database": current_db,
                            "schema": current_schema,
                            "commit_status": "failed_rolled_back",
                            "committed": False,
                            "total_written": 0,
                            "staged_written": staged_written,
                            "error_type": type(exc).__name__,
                            "pgcode": pgcode,
                            "error": err_msg,
                            "finished_at": finished_at,
                        }
                    )
                    raise CliExecutionError(
                        err_msg,
                        exit_code=1,
                        status="error",
                        commit_status="failed_rolled_back",
                        committed=False,
                        error_type=type(exc).__name__,
                        pgcode=pgcode,
                        receipt_path=str(receipt_path),
                    ) from exc
                _safe_update_receipt(
                    {
                        **base_envelope,
                        "database": current_db,
                        "schema": current_schema,
                        "commit_status": "unknown",
                        "committed": None,
                        "total_written": None,
                        "staged_written": staged_written,
                        "error_type": type(exc).__name__,
                        "pgcode": pgcode,
                        "error": err_msg,
                        "reconciliation_hint": "COMMIT outcome is unknown; run --check to verify live database state before retrying.",
                        "finished_at": finished_at,
                    }
                )
                raise CliExecutionError(
                    err_msg,
                    exit_code=3,
                    status="unknown",
                    commit_status="unknown",
                    committed=None,
                    error_type=type(exc).__name__,
                    pgcode=pgcode,
                    receipt_path=str(receipt_path),
                ) from exc

            # Stage 4: COMMIT succeeded; atomically finalize receipt as committed=true.
            finished_at = dt.datetime.now(dt.timezone.utc).isoformat()
            report = {
                **base_envelope,
                "database": current_db,
                "schema": current_schema,
                "commit_status": "committed",
                "committed": True,
                "timestamp": finished_at,
                "finished_at": finished_at,
                **result,
            }
            try:
                _atomic_update_receipt(receipt_path, report)
            except OSError as exc:
                err_msg = _sanitize_message(f"POST_COMMIT_RECEIPT_WRITE_FAILED:{receipt_path}:{exc}", secrets)
                raise CliExecutionError(
                    err_msg,
                    exit_code=1,
                    status="error",
                    commit_status="committed_receipt_write_failed",
                    committed=True,
                    error_type=type(exc).__name__,
                    receipt_path=str(receipt_path),
                    report=report,
                ) from exc
            return report
        finally:
            conn_cm.__exit__(None, None, None)
    finally:
        engine.dispose()


def main(argv: Sequence[str] | None = None) -> None:
    try:
        report = run_cli(argv)
    except AlignmentRefused as exc:
        print(
            json.dumps(
                {
                    "status": "refused",
                    "commit_status": "failed_rolled_back",
                    "committed": False,
                    "error_type": type(exc).__name__,
                    "error": _sanitize_message(str(exc)),
                    "clinical_approval": False,
                },
                ensure_ascii=False,
                sort_keys=True,
            ),
            file=sys.stderr,
        )
        raise SystemExit(2) from None
    except CliExecutionError as exc:
        payload: dict[str, Any] = {
            "status": exc.status,
            "commit_status": exc.commit_status,
            "committed": exc.committed,
            "error_type": exc.error_type,
            "pgcode": exc.pgcode,
            "error": str(exc),
            "receipt_path": exc.receipt_path,
            "clinical_approval": False,
        }
        if exc.report is not None:
            payload["report"] = exc.report
        print(json.dumps(payload, ensure_ascii=False, sort_keys=True), file=sys.stderr)
        raise SystemExit(exc.exit_code) from None
    except Exception as exc:  # noqa: BLE001
        print(
            json.dumps(
                {
                    "status": "error",
                    "commit_status": "failed_rolled_back",
                    "committed": False,
                    "error_type": type(exc).__name__,
                    "pgcode": _extract_pgcode(exc),
                    "error": _sanitize_message(str(exc)),
                    "clinical_approval": False,
                },
                ensure_ascii=False,
                sort_keys=True,
            ),
            file=sys.stderr,
        )
        raise SystemExit(1) from None
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
