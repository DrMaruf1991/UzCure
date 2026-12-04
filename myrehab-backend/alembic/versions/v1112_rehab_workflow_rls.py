"""Enforce existing clinic isolation on durable rehabilitation workflow tables."""
from alembic import op
from sqlalchemy import text

from app.db.rls import _POLICY_SUFFIX, _policy_sql

revision = "v1112_rehab_workflow_rls"
down_revision = "v1111_media_import_leases"
branch_labels = None
depends_on = None

TABLES = (
    "plan_activation_receipts",
    "plan_generation_media",
    "plan_generation_request_receipts",
    "plan_media_imports",
)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for table in TABLES:
        # The preceding migrations create all four tables. A missing table is
        # schema drift and must fail visibly, not silently report coverage.
        for statement in _policy_sql(table):
            bind.execute(text(statement))


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for table in TABLES:
        bind.execute(text(f"DROP POLICY IF EXISTS {table}_{_POLICY_SUFFIX} ON {table}"))
        bind.execute(text(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY"))
        bind.execute(text(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY"))
