"""Create backend-owned dose review receipt projection table for direct-PG engine reads.

Design constraints (jointly reviewed M1-M20):
  * Owned by the backend migration role; NO ownership takeover of v1259 objects.
  * NO trigger added to `exercise_library` (the read join on
    `(exercise_id, row_id, registry_version)` plus engine `dose_sha256` validation
    handles invalidation without colliding with concurrent release writes).
  * Least-privilege `SELECT` grant to `uzcure_v4_registry_ro` ONLY if that role exists.
    `audit_logs` is NEVER granted to `uzcure_v4_registry_ro`.
  * Read/write grant to `myrehab_app` ONLY if that role exists (for clinician web reviews).
  * NO live app code calls or backfill inside this migration: boot reconciliation
    (`app.services.registry_dose_receipt_projection --reconcile --apply`) performs
    the idempotent backfill after verifying global RLS visibility.
  * Downgrade refuses if any projected receipt row exists rather than silently deleting
    recorded receipt projections.
"""
from __future__ import annotations

from alembic import op

revision = "v1260_exercise_registry_dose_receipts"
down_revision = "v1259_clinical_exercise_knowledge_v2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE public.exercise_registry_dose_receipts (
            exercise_id VARCHAR(100) PRIMARY KEY
                REFERENCES public.exercise_library(exercise_id) ON DELETE CASCADE,
            row_id INTEGER NOT NULL CHECK (row_id > 0),
            registry_version INTEGER NOT NULL CHECK (registry_version > 0),
            audit_id BIGINT NOT NULL CHECK (audit_id > 0),
            review_id VARCHAR(128) NOT NULL CHECK (btrim(review_id) <> ''),
            source_contract VARCHAR(64) NOT NULL CHECK (source_contract = 'registry-metadata-source/3'),
            dose_sha256 CHAR(64) NOT NULL CHECK (dose_sha256 ~ '^[0-9a-f]{64}$'),
            dose_review JSONB NOT NULL CHECK (jsonb_typeof(dose_review) = 'object'),
            projected_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_exercise_registry_dose_receipts_audit_id "
        "ON public.exercise_registry_dose_receipts (audit_id)"
    )
    op.execute("REVOKE ALL ON public.exercise_registry_dose_receipts FROM PUBLIC")
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'myrehab_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE
                  ON public.exercise_registry_dose_receipts TO myrehab_app;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'uzcure_v4_registry_ro') THEN
                GRANT SELECT
                  ON public.exercise_registry_dose_receipts TO uzcure_v4_registry_ro;
            END IF;
        END$$
        """
    )


def downgrade() -> None:
    _history().refuse_if_present(
        op.get_bind(),
        "exercise_registry_dose_receipts",
        "TRUE",
        "Projected dose review receipts must be preserved; downgrade refused",
    )
    op.execute("DROP TABLE public.exercise_registry_dose_receipts")


def _history():
    """Use the chain's frozen, owner-checked history-preservation guard."""
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "frozen" / "history_preservation_20261009.py"
    spec = importlib.util.spec_from_file_location("_history_preservation_20261009", path)
    module = importlib.util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    spec.loader.exec_module(module)
    return module
