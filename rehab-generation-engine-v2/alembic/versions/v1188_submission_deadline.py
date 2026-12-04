"""Immutable submission deadline routing metadata (no clinical content)."""
from alembic import op
import sqlalchemy as sa

revision = "v1188_submission_deadline"
down_revision = "v1187_replaced_plans_are_expired"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("plan_generation_jobs", sa.Column("generation_deadline_at", sa.DateTime(timezone=True), nullable=True))
    # Legacy jobs use their earliest durable timestamp, not a deployment-time
    # reset. Freeze the accepted 240-second default for those existing records.
    if op.get_bind().dialect.name == "postgresql":
        op.execute("UPDATE plan_generation_jobs SET generation_deadline_at = created_at + INTERVAL '240 seconds' WHERE generation_deadline_at IS NULL")
        # Deferred check runs at COMMIT, so a connection/lock wait after the
        # application's final read cannot publish a result past its deadline.
        # Later clinician edits to an already-succeeded draft remain allowed.
        op.execute("""
          CREATE FUNCTION guard_generation_submission_deadline() RETURNS trigger
          LANGUAGE plpgsql AS $$
          BEGIN
            IF NEW.status = 'succeeded' AND OLD.status IN ('queued', 'running')
               AND COALESCE(NEW.generation_deadline_at, NEW.created_at + INTERVAL '240 seconds') <= clock_timestamp()
            THEN
              RAISE EXCEPTION 'Generation submission deadline expired'
                USING ERRCODE = '23514', CONSTRAINT = 'ck_plan_job_submission_deadline';
            END IF;
            RETURN NEW;
          END $$
        """)
        op.execute("""
          CREATE CONSTRAINT TRIGGER ck_plan_job_submission_deadline
          AFTER UPDATE OF status ON plan_generation_jobs
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
          EXECUTE FUNCTION guard_generation_submission_deadline()
        """)
    op.create_index("ix_plan_jobs_status_deadline", "plan_generation_jobs", ["status", "generation_deadline_at"])


def downgrade():
    # upgrade() gives back only the legacy value (created_at + 240 s) and fills a NULL
    # with it; an admitted deadline that differs from it is a recorded fact, never dropped.
    _history().refuse_if_present(
        op.get_bind(), "plan_generation_jobs",
        "generation_deadline_at IS NOT NULL AND generation_deadline_at <> created_at + INTERVAL '240 seconds'",
        "Generation deadlines must be preserved; downgrade refused",
    )
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS ck_plan_job_submission_deadline ON plan_generation_jobs")
        op.execute("DROP FUNCTION IF EXISTS guard_generation_submission_deadline()")
    op.drop_index("ix_plan_jobs_status_deadline", table_name="plan_generation_jobs")
    op.drop_column("plan_generation_jobs", "generation_deadline_at")


def _history():
    """alembic/frozen/history_preservation_20261009.py, by path (DD-9)."""
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "frozen" / "history_preservation_20261009.py"
    spec = importlib.util.spec_from_file_location("_history_preservation_20261009", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
