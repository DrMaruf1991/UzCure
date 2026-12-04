"""RLS Stage 1: permissive tenant-isolation policies on clinic-scoped tables

Enables Row-Level Security with PERMISSIVE "allow-when-unset" policies on the
Stage-1 clinical tables (rehab_plans, daily_tasks). Non-breaking by design:
while the session variable app.clinic_id is unset (the default — no app code
sets it until a later stage), the policy allows all rows, so behavior is
identical to having no RLS. Enforcement activates only where app.clinic_id is
set per transaction (wired later, behind a feature flag).

Policy/table logic lives in app.db.rls.apply_rls_policies so the migration and
the create_all paths (create_missing_tables, the test harness) stay in parity.

Revision ID: v999_rls_stage1
Revises: v998_quarantined_uploads
"""
from alembic import op

from app.db.rls import apply_rls_policies, RLS_TABLES, _POLICY_SUFFIX

revision = "v999_rls_stage1"
down_revision = "v998_quarantined_uploads"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    # Postgres-only; no-op on other backends. Idempotent.
    apply_rls_policies(bind)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    from sqlalchemy import text

    for table in RLS_TABLES:
        exists = bind.execute(text("SELECT to_regclass(:t)"), {"t": table}).scalar()
        if exists is None:
            continue
        bind.execute(text(f"DROP POLICY IF EXISTS {table}_{_POLICY_SUFFIX} ON {table}"))
        bind.execute(text(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY"))
        bind.execute(text(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY"))
