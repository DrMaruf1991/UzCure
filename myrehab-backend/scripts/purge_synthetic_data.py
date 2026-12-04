#!/usr/bin/env python3
"""Delete fixture/probe clinical data, keeping the seven workspaces demonstrable.

WHY NOT reset_dev_data.py
    It is a dev tool and is destructive here. It deletes exercise_library +
    exercise_cache -- the exercise registry, the only hardcoded clinical
    content source the product is permitted (2461 rows live) -- and it runs

        DELETE FROM users WHERE role IN ('doctor','patient','caregiver','nurse')

    which destroys Test Doctor(1), Test Patronage Nurse(3), Test Patient(4) and
    Test Caregiver(5): four of the seven passwordless Explore-workspace
    accounts the sign-in page depends on.

THE SCOPING DECISION
    Deleting all activity would leave the seven able to sign in and with
    nothing to show -- no patients, no plans, no tasks. That is not a working
    demo, it is an empty one.

    Measured live, patient_id=1 (Test Patient, user 4) already holds a complete
    clinical story: 2 plans (one active, one approved), 132 daily tasks, 4
    generation jobs, 9 assignments, 5 logs. Every other plan belongs to a probe
    fixture -- patients 58, 59, 76, 93, 151.

    So the axis is the PATIENT, not the doctor: all 7 plans and all 82
    assignments belong to the protected doctors, but they are *about* fixture
    patients. Keep patient 1 whole; delete the rest.

WHAT IS NEVER TOUCHED
    users (no account deleted or deactivated), the exercise registry, clinics,
    and every identity row owned by the seven -- measured live as
    notification_preferences 7/7, doctor_clinic_memberships 4/7, doctors 2/4,
    caregiver_links 1/1.

USAGE
    DATABASE_URL=... python scripts/purge_synthetic_data.py            # dry run
    DATABASE_URL=... python scripts/purge_synthetic_data.py --execute
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sqlalchemy import text
from _shared import get_engine

# Resolved empirically via /auth/workspace-access + /auth/me per role -- never
# by name: all seven are literally "Test <role>", so a name filter for test
# data deletes exactly what must survive.
KEEP_USERS = (1, 2, 3, 4, 5, 6, 7)
KEEP_PATIENTS = (1,)            # Test Patient -- the demonstrable record
UG = ",".join(map(str, KEEP_USERS))
PG = ",".join(map(str, KEEP_PATIENTS))

NEVER = {"users", "exercise_library", "exercise_cache", "exercises", "clinics",
         "alembic_version",
         # Append-only by database trigger: prevent_ledger_mutation() raises
         # "Evidence ledger is IMMUTABLE. Cannot DELETE rows." That is the point
         # of a clinical evidence ledger -- it outlives the records it describes,
         # so it keeps rows for patients that have been purged. doctor_signoffs
         # is FK-bound to evidence_ledger.plan_id, so it belongs to the same
         # chain: deleting it would break the trail the trigger exists to keep.
         "evidence_ledger", "doctor_signoffs"}

# identity rows: keep the seven's own, drop fixtures'
BY_USER = [("doctors", "user_id"), ("doctor_clinic_memberships", "doctor_user_id"),
           ("caregiver_links", "caregiver_user_id"),
           ("notification_preferences", "user_id")]


def q(engine, sql):
    try:
        with engine.begin() as conn:
            return conn.execute(text(sql)).scalar()
    except Exception:
        return None


def tables_with(engine, column):
    with engine.begin() as conn:
        rows = conn.execute(text(
            "select table_name from information_schema.columns "
            "where column_name=:c and table_schema='public' order by 1"), {"c": column})
        return [r[0] for r in rows if r[0] not in NEVER]


def main() -> None:
    execute = "--execute" in sys.argv
    engine = get_engine()
    print(f"keep users    : {UG}   (no account is deleted or deactivated)")
    print(f"keep patients : {PG}   (Test Patient keeps its plans/tasks)")
    print(f"mode          : {'EXECUTE' if execute else 'DRY RUN'}\n")

    for t in ("users", "exercise_library", "clinics"):
        print(f"  keeping {t}: {q(engine, f'SELECT count(*) FROM {t}')} rows")

    # Only tables whose plan_id is an integer key on rehab_plans.id. Several
    # tables carry a uuid plan_id belonging to the evidence chain instead, and
    # comparing those against rehab_plans.id fails with
    # "operator does not exist: uuid = integer" -- which the retry loop then
    # reported as a blocked table rather than as the type error it was.
    with engine.begin() as conn:
        uuid_plan = {r[0] for r in conn.execute(text(
            "select table_name from information_schema.columns "
            "where column_name='plan_id' and data_type='uuid' and table_schema='public'"))}
    plan_child = [t for t in tables_with(engine, "plan_id")
                  if t != "rehab_plans" and t not in uuid_plan]
    pat_tables = tables_with(engine, "patient_id")
    fixture_plans = (f"SELECT id FROM rehab_plans WHERE patient_id NOT IN ({PG})")

    jobs = []
    for t in plan_child:
        jobs.append((t, f"plan_id IN ({fixture_plans})"))
    for t in pat_tables:
        # "IS NULL OR" is load-bearing: SQL NOT IN never matches NULL, so an
        # orphaned fixture row keeps its place. Measured live that left 43
        # plan_generation_jobs and 252 notifications behind -- and the composer
        # lists jobs globally, so those orphans still surface on the dashboard.
        jobs.append((t, f"(patient_id IS NULL OR patient_id NOT IN ({PG}))"))
    jobs.append(("patients", f"id NOT IN ({PG})"))
    for t, col in BY_USER:
        jobs.append((t, f"{col} NOT IN ({UG})"))
    # transient auth state -- safe to clear entirely, it regenerates
    for t in ("user_sessions", "otp_codes", "password_setup_tokens"):
        jobs.append((t, "TRUE"))

    total = 0
    if not execute:
        for t, where in jobs:
            n = q(engine, f"SELECT count(*) FROM {t} WHERE {where}")
            if n:
                total += n
                print(f"  would delete {t}: {n}")
        print(f"\nrows in scope: {total}")
    else:
        # Several passes: FK order is not known up front, so a table that fails
        # because a child still references it is retried after that child goes.
        pending = list(jobs)
        for attempt in range(1, 7):
            failed, moved = [], 0
            for t, where in pending:
                try:
                    with engine.begin() as conn:
                        r = conn.execute(text(f"DELETE FROM {t} WHERE {where}"))
                    if r.rowcount:
                        print(f"  [{attempt}] deleted {t}: {r.rowcount}")
                        total += r.rowcount
                    moved += 1
                except Exception as exc:
                    failed.append((t, where, str(exc).splitlines()[0][:100]))
            pending = [(t, w) for t, w, _ in failed]
            if not pending:
                break
            print(f"  -- pass {attempt}: {len(pending)} table(s) still blocked, retrying")
        for t, w in pending:
            print(f"  ! could not clear {t}")
        print(f"\nrows deleted: {total}")

    left_u = q(engine, "SELECT count(*) FROM users")
    kept_u = q(engine, f"SELECT count(*) FROM users WHERE id IN ({UG})")
    ex = q(engine, "SELECT count(*) FROM exercise_library")
    plans = q(engine, f"SELECT count(*) FROM rehab_plans WHERE patient_id IN ({PG})")
    tasks = q(engine, f"SELECT count(*) FROM daily_tasks WHERE patient_id IN ({PG})")
    print(f"users: {left_u} (protected {kept_u}/7) | exercises: {ex} | "
          f"Test Patient plans: {plans} tasks: {tasks}")
    if execute and (kept_u != 7 or not ex or not plans):
        print("!! INVARIANT BROKEN -- the seven, the registry or the demo plan is gone")
        sys.exit(1)


if __name__ == "__main__":
    main()
