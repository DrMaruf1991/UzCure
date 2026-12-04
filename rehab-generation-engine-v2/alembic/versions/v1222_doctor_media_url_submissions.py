"""v1222: doctor-provided video addresses have a lifecycle and an authority (V3).

Owner media rules (2026-10-11): INTERNAL VIDEO FIRST -> DOCTOR-PROVIDED URL IF
MISSING -> VALIDATE -> PREVIEW -> CONFIRM -> APPROVED PATIENT DELIVERY.

Root. A doctor's Add Video address could be previewed only when a platform
administrator had already recorded source rights for that exact address, so
every real doctor address was refused 403, and a refused or unplayable address
left no record: nothing could say "quarantined, and why". Additive only:

1. `plan_media_url_submissions`: one row per Add Video attempt (plan revision,
   exercise path, source host, authority, lifecycle status, quarantine reason,
   attestation, audit events). Plan-scoped; clinic-isolated (RLS, PostgreSQL).
2. `plan_generation_media.doctor_attestation` (nullable JSON): the recorded
   attestation an inline asset rests on when no source rights are recorded.
   NULL on every existing row, so every stored preview keeps its authority.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text

revision = "v1222_doctor_media_url_submissions"
down_revision = "v1221_media_assets_and_associations"
branch_labels = None
depends_on = None

TABLE = "plan_media_url_submissions"


def _frozen(name):
    """A helper frozen in alembic/frozen (DD-9): never the live application module."""
    import importlib.util
    import sys
    from pathlib import Path

    key = f"alembic_frozen_{name}"
    if key not in sys.modules:
        path = Path(__file__).resolve().parents[1] / "frozen" / f"{name}.py"
        spec = importlib.util.spec_from_file_location(key, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("job_id", sa.String(36), sa.ForeignKey("plan_generation_jobs.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("clinic_id", sa.Integer(), nullable=False),
        sa.Column("doctor_id", sa.Integer(), nullable=False),
        sa.Column("patient_id", sa.Integer(), nullable=True),
        sa.Column("exercise_path", sa.String(100), nullable=False),
        # The exercise OCCURRENCE (domain/exercise_occurrence, root V5) the address is
        # for: the identity a confirmation binds to, whatever position it moves to.
        sa.Column("occurrence_id", sa.String(32), nullable=True),
        sa.Column("exercise_fingerprint", sa.String(64), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("source_url_sha", sa.String(64), nullable=False),
        sa.Column("source_host", sa.String(255), nullable=False),
        sa.Column("authority", sa.String(40), nullable=False),
        sa.Column("status", sa.String(48), nullable=False),
        sa.Column("quarantine_reason", sa.String(40), nullable=True),
        sa.Column("attestation", sa.JSON(), nullable=True),
        sa.Column("asset_id", sa.String(36), nullable=True),
        sa.Column("content_sha256", sa.String(64), nullable=True),
        sa.Column("events", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_plan_media_url_submissions_job_id", TABLE, ["job_id"])
    op.create_index("ix_plan_media_url_submission_scope", TABLE,
                    ["clinic_id", "job_id", "exercise_path", "created_at"])
    with op.batch_alter_table("plan_generation_media") as batch:
        batch.add_column(sa.Column("doctor_attestation", sa.JSON(), nullable=True))
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for statement in _frozen("rls_20261005")._policy_sql(TABLE):
            bind.execute(text(statement))


def downgrade() -> None:
    bind = op.get_bind()
    history = _frozen("history_preservation_20261009")
    # A doctor's recorded Add Video attempt or attestation is audit history.
    history.refuse_if_present(bind, TABLE, "TRUE",
                              "v1222 downgrade would destroy recorded Add Video attempts")
    history.refuse_if_present(bind, "plan_generation_media", "doctor_attestation IS NOT NULL",
                              "v1222 downgrade would destroy recorded doctor attestations")
    if bind.dialect.name == "postgresql":
        suffix = _frozen("rls_20261005")._POLICY_SUFFIX
        bind.execute(text(f"DROP POLICY IF EXISTS {TABLE}_{suffix} ON {TABLE}"))
    with op.batch_alter_table("plan_generation_media") as batch:
        batch.drop_column("doctor_attestation")
    op.drop_index("ix_plan_media_url_submission_scope", table_name=TABLE)
    op.drop_index("ix_plan_media_url_submissions_job_id", table_name=TABLE)
    op.drop_table(TABLE)
