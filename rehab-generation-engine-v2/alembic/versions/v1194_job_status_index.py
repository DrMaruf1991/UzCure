"""Remove the status index covered by the complete deadline index."""
from alembic import op
import sqlalchemy as sa

revision = "v1194_job_status_index"
down_revision = "v1193_usage_basis"
branch_labels = None
depends_on = None


def upgrade():
    indexes = {row["name"]: row for row in sa.inspect(op.get_bind()).get_indexes("plan_generation_jobs")}
    covering = indexes.get("ix_plan_jobs_status_deadline", {})
    if (covering.get("column_names") != ["status", "generation_deadline_at"]
        or covering.get("dialect_options", {}).get("postgresql_where") is not None):
        raise RuntimeError("Complete status/deadline covering index required")
    old = indexes.get("ix_plan_generation_jobs_status")
    if old is not None:
        if old.get("column_names") != ["status"] or old.get("unique"):
            raise RuntimeError("Unexpected status index definition; preserve it for inspection")
        op.drop_index("ix_plan_generation_jobs_status", table_name="plan_generation_jobs")


def downgrade():
    indexes = {row["name"] for row in sa.inspect(op.get_bind()).get_indexes("plan_generation_jobs")}
    if "ix_plan_generation_jobs_status" not in indexes:
        op.create_index("ix_plan_generation_jobs_status", "plan_generation_jobs", ["status"], unique=False)
