"""Content- and evidence-bound clinician review for patient education."""

from alembic import op
import sqlalchemy as sa
import importlib.util
from pathlib import Path

revision = "v1192_patient_education_reviews"
down_revision = "v1191_presentation_refresh"
branch_labels = None
depends_on = None
TABLE = "patient_education_reviews"


def upgrade():
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "card_id",
            sa.Integer(),
            sa.ForeignKey("patient_education_cards.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "patient_id",
            sa.Integer(),
            sa.ForeignKey("patients.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("clinic_id", sa.Integer(), sa.ForeignKey("clinics.id"), nullable=False),
        sa.Column("plan_id", sa.Integer(), sa.ForeignKey("rehab_plans.id"), nullable=False),
        sa.Column(
            "job_id", sa.String(36), sa.ForeignKey("plan_generation_jobs.id"), nullable=False
        ),
        sa.Column("job_edit_count", sa.Integer(), nullable=False),
        sa.Column("plan_revision", sa.String(64), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("evidence_hash", sa.String(64), nullable=False),
        sa.Column("evidence_ids", sa.JSON(), nullable=False),
        sa.Column("reviewer_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "reviewed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_by_user_id", sa.Integer(), sa.ForeignKey("users.id")),
    )
    op.create_index("ix_education_review_card_latest", TABLE, ["card_id", "id"])
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        path = Path(__file__).resolve().parents[1] / "frozen" / "rls_20261005.py"
        spec = importlib.util.spec_from_file_location("education_review_rls", path)
        frozen = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(frozen)
        for statement in frozen._patient_scoped_policy_sql(TABLE, strict=True):
            bind.execute(sa.text(statement))
        op.execute("""CREATE FUNCTION guard_education_review_identity() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF (to_jsonb(NEW)-'revoked_at'-'revoked_by_user_id') IS DISTINCT FROM (to_jsonb(OLD)-'revoked_at'-'revoked_by_user_id')
             OR OLD.revoked_at IS NOT NULL THEN
            RAISE EXCEPTION 'Education review identity is immutable' USING ERRCODE='23514';
          END IF;
          RETURN NEW;
        END $$""")
        op.execute(
            f"CREATE TRIGGER ck_education_review_identity BEFORE UPDATE ON {TABLE} FOR EACH ROW EXECUTE FUNCTION guard_education_review_identity()"
        )


def downgrade():
    if op.get_bind().execute(sa.text(f"SELECT 1 FROM {TABLE} LIMIT 1")).first():
        raise RuntimeError("Clinician review history must be preserved before downgrade")
    op.drop_table(TABLE)
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP FUNCTION guard_education_review_identity()")
