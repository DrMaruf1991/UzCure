#!/usr/bin/env python3
"""
Pre-deploy health check — catches environment & code bugs before production deploy.
Run:  python3 scripts/pre_deploy_check.py
"""

import importlib
import inspect
import sys
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
BACKEND_DIR = SCRIPT_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

_PASS, _FAIL, _WARN = "✓", "✗", "⚠"
_errors, _warnings, _passed = [], [], 0


def ok(msg):
    global _passed
    _passed += 1
    print(f"  {_PASS} {msg}")


def fail(msg, *, hint=""):
    _errors.append(msg)
    print(f"  {_FAIL} {msg}" + (f"\n      hint: {hint}" if hint else ""))


def warn(msg):
    _warnings.append(msg)
    print(f"  {_WARN} {msg}")


def gate(title):
    print(f"\n{'─' * 60}\n  GATE: {title}\n{'─' * 60}")


REQUIRED_USER_COLUMNS = [
    "phone_verified",
    "refresh_token_hash",
    "refresh_token_jti",
    "refresh_token_expires_at",
]
REQUIRED_PATIENT_COLUMNS = [
    "enrollment_status",
    "enrolled_at",
    "is_pilot",
    "primary_language",
    "has_caregiver",
    "gender_identity",
    "region_type",
    "literacy_level",
]
REQUIRED_TABLES = [
    "users",
    "patients",
    "patient_enrollment_events",
    "exercise_library",
    "rehab_plans",
    "rehab_phases",
    # drug_local_aliases was here until v1010_drop_drug_tables removed it,
    # with the nine other drug tables, when drug reasoning moved to the
    # external model. Requiring it made this check fail against any
    # correctly-migrated database, production included.
    "diagnosis_local_aliases",
    "doctor_study_stats",
    "doctor_journal_feeds",
    "doctor_board_questions",
    "patient_education_cards",
    "patient_learning_stats",
]
REQUIRED_IMPORTS = [
    ("app.features.plan_generation.application.candidate_runner", "run_candidate_generation"),
    ("app.features.plan_generation.jobs.worker", "schedule_job"),
    ("app.features.plan_generation.api.routes", "router"),
]
EXPECTED_SIGNATURES: list[tuple[str, str, list[str]]] = []


def check_db_columns():
    gate("DB Column Parity  (users + patients)")
    import os

    if not os.environ.get("DATABASE_URL"):
        warn("DATABASE_URL not set — skipping DB column checks (offline mode)")
        return
    from sqlalchemy import create_engine, text

    engine = create_engine(os.environ["DATABASE_URL"])
    with engine.connect() as conn:
        for table, columns in [
            ("users", REQUIRED_USER_COLUMNS),
            ("patients", REQUIRED_PATIENT_COLUMNS),
        ]:
            for col in columns:
                row = conn.execute(
                    text(
                        "SELECT 1 FROM information_schema.columns WHERE table_name=:t AND column_name=:c"
                    ),
                    {"t": table, "c": col},
                ).first()
                if row:
                    ok(f"{table}.{col}")
                else:
                    fail(
                        f"MISSING COLUMN: {table}.{col}",
                        hint=f"ALTER TABLE {table} ADD COLUMN {col} …",
                    )
    engine.dispose()


def check_db_tables():
    gate("Required DB Tables")
    import os

    if not os.environ.get("DATABASE_URL"):
        warn("DATABASE_URL not set — skipping table checks (offline mode)")
        return
    from sqlalchemy import create_engine, text

    engine = create_engine(os.environ["DATABASE_URL"])
    with engine.connect() as conn:
        for tbl in REQUIRED_TABLES:
            row = conn.execute(
                text(
                    "SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name=:t"
                ),
                {"t": tbl},
            ).first()
            if row:
                ok(tbl)
            else:
                fail(f"MISSING TABLE: {tbl}", hint="alembic upgrade head")
    engine.dispose()


def check_imports():
    gate("Import Names")
    for module_path, name in REQUIRED_IMPORTS:
        try:
            mod = importlib.import_module(module_path)
            obj = getattr(mod, name, None)
            if obj is None:
                fail(f"{module_path}.{name} — name not found")
            else:
                ok(f"{module_path}.{name}")
        except Exception as exc:
            fail(f"IMPORT ERROR: {module_path}.{name} — {exc}")


def check_signatures():
    gate("Function Signatures (argument order)")
    if not EXPECTED_SIGNATURES:
        ok("No signature gates configured")
        return
    for module_path, func_name, expected_params in EXPECTED_SIGNATURES:
        try:
            mod = importlib.import_module(module_path)
            func = getattr(mod, func_name)
            params = list(inspect.signature(func).parameters.keys())
            if params[: len(expected_params)] == expected_params:
                ok(f"{func_name}({', '.join(params[: len(expected_params)])})")
            else:
                fail(
                    f"{func_name} — expected ({', '.join(expected_params)}), got ({', '.join(params[: len(expected_params)])})"
                )
        except Exception as exc:
            fail(f"SIGNATURE CHECK ERROR: {func_name} — {exc}")


def check_plan_v2_files():
    gate("Plan-v2 module presence")
    feature_dir = BACKEND_DIR / "app" / "features" / "plan_generation"
    expected = [
        "api/routes.py",
        "application/candidate_runner.py",
        "jobs/worker.py",
    ]
    for rel in expected:
        path = feature_dir / rel
        if path.exists():
            ok(f"plan_generation/{rel}")
        else:
            fail(f"MISSING: app/features/plan_generation/{rel}")


def main():
    t0 = time.time()
    print("=" * 60 + "\n  MyRehab Pre-Deploy Health Check\n" + "=" * 60)
    check_db_columns()
    check_db_tables()
    check_imports()
    check_signatures()
    check_plan_v2_files()
    elapsed = time.time() - t0
    print(
        f"\n{'=' * 60}\n  {_passed} passed  |  {len(_errors)} failed  |  {len(_warnings)} warnings  |  {elapsed:.1f}s"
    )
    if _errors:
        print(f"\n  FAILED — {len(_errors)} issue(s):")
        for i, e in enumerate(_errors, 1):
            print(f"    {i}. {e}")
        print("=" * 60)
        sys.exit(1)
    else:
        print("\n  ALL GATES PASSED — safe to deploy")
        if _warnings:
            print(f"  ({len(_warnings)} warning(s) — review recommended)")
        print("=" * 60)
        sys.exit(0)


if __name__ == "__main__":
    main()
