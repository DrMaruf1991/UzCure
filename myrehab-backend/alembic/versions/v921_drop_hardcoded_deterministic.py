"""v921: Drop hardcoded deterministic tables

The canned per-condition content tables below were removed from the codebase
on 2026-04-22 because they violated MyRehab's "plan must be individualized
per patient" architecture directive. The LLM now composes per-patient
diet/supplements/outcome scales/RTW using the validated internal registry
(exercise_library, drug-class registry, PGx, drug-safety oracle, safety
rules) passed in as prompt context.

Dropped:
- ``safe_fallback_library``  (15 canned fallback exercises)
- ``safe_fallback_shells``   (9 per-specialty canned plan shells)
- ``diet_rules``             (1 row, generic per-condition diet text)
- ``supplement_rules``       (1 row, generic per-condition supplement text)

Kept:
- ``safe_fallback_used_log`` — still used by fortress_audit for FDA SaMD
  audit-trail compliance; FK to safe_fallback_library dropped.
- ``registry_gap_tracker``   — orthogonal gap-analysis telemetry.
- ``exercise_library``       — the validated internal registry (moat, per
  the MyRehab architecture vision).

Revision ID: v921_drop_hardcoded_determin
Revises: v920_drop_jitsi_residue
Create Date: 2026-04-22
"""
from typing import Union

from alembic import op

revision: str = "v921_drop_hardcoded_determin"
down_revision: Union[str, None] = "v920_drop_jitsi_residue"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Drop the FK from safe_fallback_used_log → safe_fallback_library before
    # dropping the parent table. The constraint name may vary by deploy; use a
    # safe IF-EXISTS approach.
    op.execute("""
        DO $$
        DECLARE
            constraint_name_var TEXT;
        BEGIN
            SELECT conname INTO constraint_name_var
            FROM pg_constraint
            WHERE conrelid = 'public.safe_fallback_used_log'::regclass
              AND contype = 'f'
              AND confrelid = 'public.safe_fallback_library'::regclass
            LIMIT 1;

            IF constraint_name_var IS NOT NULL THEN
                EXECUTE format('ALTER TABLE public.safe_fallback_used_log DROP CONSTRAINT %I', constraint_name_var);
            END IF;
        EXCEPTION WHEN undefined_table THEN
            -- safe_fallback_library already gone; nothing to drop.
            NULL;
        END $$;
    """)

    # Widen fallback_id to VARCHAR(40). After the library was removed, the field
    # now stores free-text identifiers for fortress-audit purposes — registry
    # ``exercise_id`` values or internal decision codes which frequently exceed
    # the original 20-character cap (e.g. ``EX_NEURO_SIT_TO_STAND_ASSISTED`` is
    # 30 chars). Matches the updated ORM in
    # ``app/models/safe_fallback_used_log.py``.
    op.execute("""
        ALTER TABLE public.safe_fallback_used_log
        ALTER COLUMN fallback_id TYPE VARCHAR(40)
    """)

    # Drop the canned content tables. CASCADE to clean any stray dependent
    # objects (indexes, triggers) we may not know about.
    op.execute("DROP TABLE IF EXISTS public.safe_fallback_library CASCADE")
    op.execute("DROP TABLE IF EXISTS public.safe_fallback_shells CASCADE")
    op.execute("DROP TABLE IF EXISTS public.diet_rules CASCADE")
    op.execute("DROP TABLE IF EXISTS public.supplement_rules CASCADE")


def downgrade() -> None:
    # Irreversible: the canned content tables are intentionally removed per
    # architecture vision. Restoration would require reverting the deletion
    # of the model files, seeders, and endpoint in the same change. This
    # migration is deliberately one-way.
    raise RuntimeError(
        "v921_drop_hardcoded_deterministic is one-way. "
        "The canned-content tables were removed intentionally per "
        "architecture vision. Restore from backup dump if truly needed."
    )
