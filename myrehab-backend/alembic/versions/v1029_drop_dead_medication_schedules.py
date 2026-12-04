"""v1029: drop the dead medication_schedules table

`medication_schedules` was the v1.0 medication API's storage (doctor sets med
times → patient reads schedule → reminder cron). It was superseded by
`patient_medications` (the reconciliation-gated record that actually drives the
medication reminder / missed-dose crons, the safety `known_medications`, and the
patient medication UI). Nothing live read `medication_schedules`:

  * the `/api/medication-schedule` router had no client (web/mobile/landing) —
    the frontend calls `/api/patient-medications/*` exclusively;
  * no service, worker or scheduler queried the table;
  * the plan writer wrote it at approve and toggled it at deliver, but those
    were dead double-writes with no reader.

The ORM model, the endpoint router (+ its mount), the plan-writer writes, and
the RLS registration were removed in the same change, so leaving the table would
be ORM-less "migration-only" drift — exactly what the schema-drift gate freezes
at zero. Dropping it here keeps ORM and DB in sync.

On a fresh database the table is empty. In production it holds only AI-derived
per-plan medication copies, all of which are regenerable from the plan and none
of which any live path reads. No incoming foreign keys reference it (verified),
so the drop is safe and idempotent. Reversible only by restore — ensure a backup
exists before deploying (standard for a destructive migration). downgrade() is a
documented no-op (recreating the empty table would restore no data and only
reintroduce the drift), mirroring v1027.

Revision ID: v1029_drop_dead_medication_schedules
Revises: v1028_add_blood_glucose_vital
Create Date: 2026-07-10
"""

from __future__ import annotations

import logging

from alembic import op
from sqlalchemy import inspect

# revision identifiers, used by Alembic.
revision = "v1029_drop_dead_medication_schedules"
down_revision = "v1028_add_blood_glucose_vital"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")


def upgrade() -> None:
    conn = op.get_bind()
    insp = inspect(conn)
    if "medication_schedules" in set(insp.get_table_names()):
        op.drop_table("medication_schedules")
        logger.info("v1029: dropped dead medication_schedules table")
    else:
        logger.info("v1029: medication_schedules already absent (no-op)")


def downgrade() -> None:
    # The table backed the superseded v1.0 medication API; its model, endpoints
    # and writes are gone. Recreating an empty table would restore no data and
    # reintroduce the inverse drift this removes, so downgrade is a no-op
    # (parallels v1027).
    pass
