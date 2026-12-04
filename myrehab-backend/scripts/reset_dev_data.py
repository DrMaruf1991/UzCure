#!/usr/bin/env python3
"""
Reset dev data: clears exercises + all doctor/patient data.
Keeps: super_admin, clinic_admin, reference tables.

Usage:
    DATABASE_URL=postgresql://... python scripts/reset_dev_data.py
    DATABASE_URL=postgresql://... python scripts/reset_dev_data.py --yes
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sqlalchemy import text
from _shared import get_engine


# Each table deleted in its own transaction — one fail doesn't cascade
TABLES_IN_ORDER = [
    # Plan children
    "plan_item_evidence",
    "plan_delivery_confirmation",
    "plan_expiration",
    "plan_lineage",
    "active_plan_mutex",
    "plan_generation_cache",
    "plan_exercises",
    "evidence_ledger",
    "rehab_plans",
    # Daily activity
    "daily_log_history",
    "daily_logs",
    "daily_tasks",
    "exercise_session_results",
    "medication_schedules",
    "compliance_logs",
    # Clinical
    "baseline_assessments",
    "alerts",
    "caregiver_alerts",
    "ai_audit_logs",
    "clinical_safety_modifiers",
    # MDT
    "mdt_notes",
    "mdt_meetings",
    "mdt_members",
    "mdt_teams",
    # Messaging
    "messages",
    "conversations",
    # Education / notifications
    "eb_doctor_updates",
    "doctor_eb_preferences",
    "doctor_study_stats",
    # Doctor-patient relationship
    "doctor_patient_assignment_events",
    "doctor_patient",
    "doctor_clinic_membership",
    "doctor_signoffs",
    "doctor_actions",
    "doctor_reviews",
    # Core entities
    "patients",
    "doctors",
    # Sessions
    "user_sessions",
    "otp_codes",
    # Users last
    "users__doctor_patient",  # handled separately below
]

EXERCISE_TABLES = ["exercise_library", "exercise_cache"]


def delete_table(engine, table: str) -> int:
    try:
        with engine.begin() as conn:
            r = conn.execute(text(f"DELETE FROM {table}"))
            return r.rowcount
    except Exception as exc:
        short = str(exc).split("\n")[0][:90]
        print(f"  ~ {table}: skipped ({short})")
        return -1


def reset_dev_data() -> None:
    engine = get_engine()

    print("\n── Exercise data ─────────────────────────────")
    for t in EXERCISE_TABLES:
        n = delete_table(engine, t)
        if n >= 0:
            print(f"  ✓ {t}: {n} rows")

    print("\n── Patient / doctor data ─────────────────────")
    for t in [x for x in TABLES_IN_ORDER if x != "users__doctor_patient"]:
        n = delete_table(engine, t)
        if n >= 0:
            print(f"  ✓ {t}: {n} rows")

    print("\n── Users (doctor/patient roles) ──────────────")
    try:
        with engine.begin() as conn:
            r = conn.execute(
                text("DELETE FROM users WHERE role IN ('doctor','patient','caregiver','nurse')")
            )
            print(f"  ✓ users: {r.rowcount} rows")
    except Exception as e:
        print(f"  ~ users: {str(e).split(chr(10))[0][:90]}")

    print("\nDone. super_admin and clinic_admin users preserved.")


if __name__ == "__main__":
    if "--yes" not in sys.argv:
        print("Deletes: exercises, doctors, patients and their clinical data.")
        print("Keeps: super_admin, clinic_admin, reference tables.\n")
        if input("Type 'yes' to confirm: ").strip().lower() != "yes":
            print("Aborted.")
            sys.exit(0)
    reset_dev_data()
