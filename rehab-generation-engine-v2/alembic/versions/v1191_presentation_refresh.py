"""Durable, separately bounded presentation refreshes of a specific edited master."""

from alembic import op
import sqlalchemy as sa
import importlib.util
from pathlib import Path

revision = "v1191_presentation_refresh"
down_revision = "v1190_retire_plan_cache"
branch_labels = None
depends_on = None
TABLE = "plan_presentation_refreshes"


def upgrade():
    op.create_table(
        TABLE,
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column(
            "job_id",
            sa.String(36),
            sa.ForeignKey("plan_generation_jobs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("clinic_id", sa.Integer(), nullable=False),
        sa.Column("doctor_id", sa.Integer(), nullable=False),
        sa.Column("master_revision", sa.String(64), nullable=False),
        sa.Column("idempotency_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True)),
        sa.Column("claim_token", sa.String(32)),
        sa.Column("worker_id", sa.String(100)),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("master_snapshot", sa.LargeBinary(), nullable=False),
        sa.Column("result_snapshot", sa.LargeBinary()),
        sa.Column("error_code", sa.String(80)),
        sa.UniqueConstraint("job_id", "master_revision", name="uq_presentation_refresh_master"),
        sa.UniqueConstraint("job_id", "idempotency_hash", name="uq_presentation_refresh_request"),
        sa.CheckConstraint(
            "status IN ('queued','running','succeeded','failed','stale','expired')",
            name="ck_presentation_refresh_status",
        ),
    )
    op.create_index("ix_plan_presentation_refreshes_job_id", TABLE, ["job_id"])
    op.create_index("ix_presentation_refresh_queue", TABLE, ["status", "created_at"])
    op.add_column("plan_generation_calls", sa.Column("refresh_id", sa.String(32), nullable=True))
    op.create_foreign_key(
        "fk_plan_call_refresh",
        "plan_generation_calls",
        TABLE,
        ["refresh_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index("ix_plan_generation_calls_refresh_id", "plan_generation_calls", ["refresh_id"])
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        path = Path(__file__).resolve().parents[1] / "frozen" / "rls_20261005.py"
        spec = importlib.util.spec_from_file_location("frozen_refresh_rls", path)
        frozen = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(frozen)
        for statement in frozen._patient_scoped_policy_sql(
            TABLE,
            fk_column="job_id",
            parent_table="plan_generation_jobs",
            suffix=frozen._JOB_SCOPED_POLICY_SUFFIX,
        ):
            bind.execute(sa.text(statement))
        op.execute("""CREATE FUNCTION guard_presentation_refresh_identity() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF NEW.job_id IS DISTINCT FROM OLD.job_id OR NEW.master_revision IS DISTINCT FROM OLD.master_revision
             OR NEW.clinic_id IS DISTINCT FROM OLD.clinic_id OR NEW.doctor_id IS DISTINCT FROM OLD.doctor_id
             OR NEW.created_at IS DISTINCT FROM OLD.created_at OR NEW.deadline_at IS DISTINCT FROM OLD.deadline_at
             OR NEW.idempotency_hash IS DISTINCT FROM OLD.idempotency_hash OR NEW.master_snapshot IS DISTINCT FROM OLD.master_snapshot
          THEN RAISE EXCEPTION 'Presentation refresh identity is immutable' USING ERRCODE='23514'; END IF;
          RETURN NEW;
        END $$""")
        op.execute(
            f"CREATE TRIGGER ck_refresh_identity BEFORE UPDATE ON {TABLE} FOR EACH ROW EXECUTE FUNCTION guard_presentation_refresh_identity()"
        )
        op.execute("""CREATE FUNCTION guard_presentation_refresh_deadline() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF NEW.status='succeeded' AND OLD.status <> 'succeeded' AND NEW.deadline_at <= clock_timestamp()
          THEN RAISE EXCEPTION 'Presentation refresh deadline expired' USING ERRCODE='23514',CONSTRAINT='ck_refresh_deadline'; END IF;
          RETURN NEW;
        END $$""")
        op.execute(
            f"CREATE CONSTRAINT TRIGGER ck_refresh_deadline AFTER UPDATE ON {TABLE} DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION guard_presentation_refresh_deadline()"
        )


def downgrade():
    if op.get_bind().execute(sa.text(f"SELECT 1 FROM {TABLE} LIMIT 1")).first():
        raise RuntimeError("Refresh records contain paid-work history; preserve before downgrade")
    op.drop_index("ix_plan_generation_calls_refresh_id", table_name="plan_generation_calls")
    op.drop_constraint("fk_plan_call_refresh", "plan_generation_calls", type_="foreignkey")
    op.drop_column("plan_generation_calls", "refresh_id")
    op.drop_table(TABLE)
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP FUNCTION guard_presentation_refresh_identity()")
        op.execute("DROP FUNCTION guard_presentation_refresh_deadline()")
