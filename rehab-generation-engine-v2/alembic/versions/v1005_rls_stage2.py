"""RLS Stage 2: widen tenant-isolation to the patient clinical tables (+ merge heads)

This revision does two things:

1. **Merges the three open heads** into a single head. The migration history had
   branched into ``v1004_encrypt_clinical_phi_inplace``,
   ``v1000_rls_stage1_harden`` and ``v999_ai_audit_hash_chain`` (``start.sh`` runs
   ``alembic upgrade heads``, so the branch was functional but untidy). A tuple
   ``down_revision`` is a standard alembic merge — it has no schema effect of its
   own beyond joining the branches so all of their tables exist before step 2.

2. **Widens RLS** from the two Stage-1 tables (rehab_plans, daily_tasks) to the
   curated set of clinic-scoped patient clinical / plan / safety / consent tables
   listed in ``app.db.rls._RLS_TABLES_STAGE2``. Policy/table logic lives in
   ``apply_rls_policies`` so the migration and the create_all paths
   (create_missing_tables, the test harness) stay in parity.

NON-BREAKING by design: the policies are PERMISSIVE and "allow-when-unset". While
``app.clinic_id`` is unset (the default — nothing sets it until the
``rls_tenant_isolation`` feature flag is turned on in a later stage), every policy
allows all rows, so behaviour is byte-identical to having no RLS. This revision
only enlarges the database-level backstop; it changes nothing observable today.

Postgres-only; a no-op on other backends (e.g. the SQLite fast test job).

Revision ID: v1005_rls_stage2
Revises: v1004_encrypt_clinical_phi_inplace, v1000_rls_stage1_harden, v999_ai_audit_hash_chain
"""

from alembic import op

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


_frozen_module = _frozen("rls_20261005")
apply_rls_policies = _frozen_module.apply_rls_policies
_RLS_TABLES_STAGE2 = _frozen_module._RLS_TABLES_STAGE2
_POLICY_SUFFIX = _frozen_module._POLICY_SUFFIX

revision = "v1005_rls_stage2"
down_revision = (
    "v1004_encrypt_clinical_phi_inplace",
    "v1000_rls_stage1_harden",
    "v999_ai_audit_hash_chain",
)
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Idempotent, Postgres-only. Reads the (now widened) RLS_TABLES and enables
    # RLS + the permissive clinic-isolation policy on each table that exists.
    apply_rls_policies(op.get_bind())


def downgrade() -> None:
    # Remove ONLY the Stage-2 additions, leaving the Stage-1 tables enabled
    # (v999_rls_stage1's downgrade handles those if the chain is unwound further).
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    from sqlalchemy import text

    for table in _RLS_TABLES_STAGE2:
        exists = bind.execute(text("SELECT to_regclass(:t)"), {"t": table}).scalar()
        if exists is None:
            continue
        bind.execute(text(f"DROP POLICY IF EXISTS {table}_{_POLICY_SUFFIX} ON {table}"))
        bind.execute(text(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY"))
        bind.execute(text(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY"))
