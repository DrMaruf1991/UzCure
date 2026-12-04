"""
Backfill PHI from patients table into users.

For every patient row this script:
  1. If patient.user_id is NULL, creates a placeholder User row (role=patient,
     hashed_password='!PENDING_REGISTRATION', is_active=True) and links it.
  2. Copies patient.name into user.full_name when user.full_name is empty.
  3. Copies patient.phone into user.phone when user.phone is empty.

Idempotent. Safe to re-run.

Usage:
    python -m app.scripts.backfill_user_phi_from_patient            # dry-run
    python -m app.scripts.backfill_user_phi_from_patient --apply    # commit

Required because Phase 1/2 of the PHI centralization migration switched all
reads/writes to users.full_name and users.phone. Older patient rows still
carry the canonical value on patients.name / patients.phone. This script
moves the value before the column-drop migration runs.
"""

import argparse
import logging
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from sqlalchemy.orm import joinedload  # noqa: E402

from app.db.database import SessionLocal  # noqa: E402
from app.models.patient import Patient  # noqa: E402
from app.models.user import User  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("backfill_user_phi")


def run(apply: bool) -> int:
    db = SessionLocal()
    try:
        rows = db.query(Patient).options(joinedload(Patient.user)).order_by(Patient.id).all()
        logger.info("Scanning %d patient rows (apply=%s)", len(rows), apply)

        orphans_created = 0
        names_copied = 0
        phones_copied = 0
        skipped = 0

        # Patient.name / Patient.phone columns were dropped by migration v960.
        # Read them defensively via raw SQL so the script stays runnable on
        # already-migrated databases as a no-op (returns no rows for those columns).
        from sqlalchemy import text

        try:
            legacy_phi = {
                row.id: (row.name, row.phone)
                for row in db.execute(text("SELECT id, name, phone FROM patients")).fetchall()
            }
            legacy_available = True
        except Exception:
            legacy_phi = {}
            legacy_available = False
            logger.info(
                "Legacy patients.name/phone columns not present; only orphan-user check runs."
            )

        for p in rows:
            user = p.user
            patient_name, patient_phone = (
                (legacy_phi.get(p.id) or (None, None)) if legacy_available else (None, None)
            )

            if user is None:
                if not (patient_name or patient_phone):
                    skipped += 1
                    continue
                user = User(
                    role="patient",
                    hashed_password="!PENDING_REGISTRATION",
                    is_active=True,
                    phone_verified=False,
                )
                user.full_name = patient_name
                if patient_phone:
                    user.phone = patient_phone
                db.add(user)
                db.flush()
                p.user_id = user.id
                orphans_created += 1
                logger.info("patient %d: created placeholder user %d", p.id, user.id)
                continue

            if patient_name and not user.full_name:
                user.full_name = patient_name
                names_copied += 1
                logger.info("patient %d / user %d: copied full_name", p.id, user.id)

            if patient_phone and not user.phone:
                user.phone = patient_phone
                phones_copied += 1
                logger.info("patient %d / user %d: copied phone", p.id, user.id)

        logger.info(
            "Summary: orphans_created=%d names_copied=%d phones_copied=%d skipped=%d",
            orphans_created,
            names_copied,
            phones_copied,
            skipped,
        )

        if apply:
            db.commit()
            logger.info("Committed.")
        else:
            db.rollback()
            logger.info("Dry-run; no changes committed. Re-run with --apply.")
        return 0
    finally:
        db.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Commit changes (default is dry-run)")
    args = parser.parse_args()
    return run(apply=args.apply)


if __name__ == "__main__":
    sys.exit(main())
