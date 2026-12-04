"""v957: encrypt PHI columns on plan_generation_jobs and ai_suggested_exercises.

Closes a security gap left by v938 (which created these tables with plaintext
JSON / VARCHAR columns) and v951 (which encrypted patient sub-tables but
skipped these). PHI involved:

    plan_generation_jobs.request_payload  -> full case_history_text (PHI)
    plan_generation_jobs.result_json      -> patient_name, diagnosis_short,
                                             medication_schedule (all PHI)
    ai_suggested_exercises.condition      -> patient diagnosis text (PHI)

Per project policy (`.claude/rules/security.md`), free-text case history,
diagnosis, patient name, and patient-bound medication lists must be Fernet-
encrypted at rest via `ENCRYPTION_KEY_V1`. v951 set the precedent for
`patient_medications`, `patient_allergies`, `patient_lab_results`,
`patient_consent_records`; this brings the same baseline to the v2 plan
generation feature.

Approach
--------
The new plan_v2 feature is not yet in production (prod alembic head per
`CLAUDE.local.md` is v928). Job-queue tables hold ephemeral state — drafts,
in-flight work, error messages. Any rows that exist locally / on staging are
disposable. So this migration:

1. Truncates `plan_generation_jobs` and `ai_suggested_exercises` (clears
   any plaintext PHI accumulated in dev).
2. Alters PHI columns to `LargeBinary` (matching v951's storage shape).
3. Application layer reads/writes via the new `EncryptedJSON` /
   `EncryptedString` TypeDecorators in `app/core/encryption.py`.

Downgrade restores the original column types, again with truncation, since
encrypted bytes cannot be cast back to plaintext JSON without the key.

Revision ID: v957_encrypt_plan_generation_phi
Revises: v956_plan_delivery_fk_fix
Create Date: 2026-05-06
"""
import sqlalchemy as sa
from alembic import op


revision = "v957_encrypt_plan_generation_phi"
down_revision = "v956_plan_delivery_fk_fix"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing = set(inspector.get_table_names())

    if "plan_generation_jobs" in existing:
        op.execute("DELETE FROM plan_generation_jobs")
        op.drop_column("plan_generation_jobs", "request_payload")
        op.add_column(
            "plan_generation_jobs",
            sa.Column("request_payload", sa.LargeBinary(), nullable=False),
        )
        op.drop_column("plan_generation_jobs", "result_json")
        op.add_column(
            "plan_generation_jobs",
            sa.Column("result_json", sa.LargeBinary(), nullable=True),
        )

    if "ai_suggested_exercises" in existing:
        op.execute("DELETE FROM ai_suggested_exercises")
        op.drop_column("ai_suggested_exercises", "condition")
        op.add_column(
            "ai_suggested_exercises",
            sa.Column("condition", sa.String(length=2048), nullable=True),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing = set(inspector.get_table_names())

    if "plan_generation_jobs" in existing:
        op.execute("DELETE FROM plan_generation_jobs")
        op.drop_column("plan_generation_jobs", "request_payload")
        op.add_column(
            "plan_generation_jobs",
            sa.Column("request_payload", sa.JSON(), nullable=False),
        )
        op.drop_column("plan_generation_jobs", "result_json")
        op.add_column(
            "plan_generation_jobs",
            sa.Column("result_json", sa.JSON(), nullable=True),
        )

    if "ai_suggested_exercises" in existing:
        op.execute("DELETE FROM ai_suggested_exercises")
        op.drop_column("ai_suggested_exercises", "condition")
        op.add_column(
            "ai_suggested_exercises",
            sa.Column("condition", sa.String(length=300), nullable=True),
        )
