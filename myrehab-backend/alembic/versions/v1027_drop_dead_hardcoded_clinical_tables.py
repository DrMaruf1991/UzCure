"""v1027: drop the 6 dead hardcoded-clinical tables

These six tables backed hardcoded per-condition / per-drug clinical-knowledge
models that were removed under the MyRehab universality mandate (only the
exercise registry may be hardcoded clinical content; every other clinical rule
is LLM- + evidence-derived per patient):

  * clinical_guidelines        (ClinicalGuideline -- per-condition guideline table)
  * clinical_safety_modifiers  (ClinicalSafetyModifier -- condition->restriction rules)
  * condition_phase_rules      (ConditionPhaseRule -- per-condition phase templates)
  * progression_rules          (ProgressionRule -- per-condition progression pathways)
  * local_foods                (LocalFood -- hardcoded diet + food-drug warnings)
  * supplement_catalogue       (SupplementCatalogue -- supplement-warning table)

The ORM models, seeds and APIs were deleted in the mandate-remediation commits,
but the CREATE-TABLE migrations remained, leaving these as ORM-less "migration-
only" tables. That is exactly the inverse table drift the schema-drift gate
freezes at zero, so it must be resolved by DROPPING the tables (they must not
exist), not by re-adding models. No ORM model maps them and nothing references
them (no incoming foreign keys -- verified), so the drop is safe and idempotent.

On a fresh database they are empty. In production they hold only the old
hardcoded seed rows, which are intentionally removed. Reversible only by restore
-- ensure a database backup exists before deploying (standard for a destructive
migration). downgrade() is a documented no-op (recreating the empty hardcoded
tables would restore no data and only reintroduce the drift), mirroring v1020.

Revision ID: v1027_drop_dead_hardcoded_clinical_tables
Revises: v1026_patient_medication_reconciliation
Create Date: 2026-07-10
"""

from __future__ import annotations

import logging

from alembic import op
from sqlalchemy import inspect

# revision identifiers, used by Alembic.
revision = "v1027_drop_dead_hardcoded_clinical_tables"
down_revision = "v1026_patient_medication_reconciliation"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

_DEAD_HARDCODED_CLINICAL_TABLES: list[str] = [
    "clinical_guidelines",
    "clinical_safety_modifiers",
    "condition_phase_rules",
    "progression_rules",
    "local_foods",
    "supplement_catalogue",
]


def upgrade() -> None:
    conn = op.get_bind()
    insp = inspect(conn)
    existing = set(insp.get_table_names())
    dropped = 0
    for table in _DEAD_HARDCODED_CLINICAL_TABLES:
        if table in existing:
            op.drop_table(table)
            dropped += 1
    logger.info("v1027: dropped %d dead hardcoded-clinical table(s)", dropped)


def downgrade() -> None:
    # These tables backed hardcoded clinical-knowledge that the universality
    # mandate forbids; the models/seeds/APIs are gone. Recreating empty tables
    # would restore no data and reintroduce the inverse drift this removes, so
    # downgrade is intentionally a no-op (parallels v1020).
    pass
