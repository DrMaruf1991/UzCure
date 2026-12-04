#!/usr/bin/env python3
"""Delete all rehab plan data from DB. Run from scripts/ directory with DATABASE_URL set."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import text
from _shared import get_engine

# Delete order matters due to FK constraints (children first)
TABLES_IN_ORDER = [
    "plan_item_evidence",
    "plan_delivery_confirmation",
    "plan_expiration",
    "plan_visibility",
    "plan_lineage",
    "active_plan_mutex",
    "plan_generation_cache",
    "plan_exercises",
    "rehab_plans",
]


def clear_plans() -> None:
    engine = get_engine()
    for table in TABLES_IN_ORDER:
        try:
            with engine.begin() as conn:
                result = conn.execute(text(f"DELETE FROM {table}"))
                print(f"  ✓ {table}: {result.rowcount} rows deleted")
        except Exception as exc:
            # Short error — table may not exist
            short = str(exc).split("\n")[0]
            print(f"  ~ {table}: skipped ({short})")
    print("\nDone. All rehab plan data cleared.")


if __name__ == "__main__":
    confirm = input("Delete ALL rehab plan data? Type 'yes' to confirm: ")
    if confirm.strip().lower() != "yes":
        print("Aborted.")
        sys.exit(0)
    clear_plans()
