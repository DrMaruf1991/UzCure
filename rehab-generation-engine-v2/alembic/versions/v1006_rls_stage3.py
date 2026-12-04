"""RLS Stage 3: patient-scoped tenant isolation (tables with no clinic_id column)

Extends the database-level tenant backstop to the clinical tables that are
scoped INDIRECTLY through their patient (patient_allergies, patient_lab_results,
patient_consent_records, nurse_visits, caregiver_links). These have a NOT-NULL
patient_id but no clinic_id, so they get a subquery policy that resolves the
clinic via patients:

    patient_id IN (SELECT id FROM patients WHERE clinic_id = <app.clinic_id>)

Policy/table logic lives in app.db.rls.apply_patient_scoped_rls_policies so the
migration and the create_all paths (create_missing_tables, the test harness)
stay in parity.

NON-BREAKING by design: the policies are PERMISSIVE and "allow-when-unset". While
app.clinic_id is unset (the default until the rls_tenant_isolation flag is turned
on) every policy allows all rows, so behaviour is byte-identical to having no
RLS. This only widens the backstop; it changes nothing observable today.

Postgres-only; a no-op on other backends (e.g. the SQLite fast test job).

Revision ID: v1006_rls_stage3
Revises: v1005_rls_stage2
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
apply_patient_scoped_rls_policies = _frozen_module.apply_patient_scoped_rls_policies
RLS_PATIENT_SCOPED_TABLES = _frozen_module.RLS_PATIENT_SCOPED_TABLES
_PATIENT_SCOPED_POLICY_SUFFIX = _frozen_module._PATIENT_SCOPED_POLICY_SUFFIX

revision = "v1006_rls_stage3"
down_revision = "v1005_rls_stage2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Idempotent, Postgres-only. Enables RLS + the permissive patient-scoped
    # clinic-isolation policy on each Stage-3 table that exists.
    apply_patient_scoped_rls_policies(op.get_bind())


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    from sqlalchemy import text

    for table in RLS_PATIENT_SCOPED_TABLES:
        exists = bind.execute(text("SELECT to_regclass(:t)"), {"t": table}).scalar()
        if exists is None:
            continue
        bind.execute(
            text(f"DROP POLICY IF EXISTS {table}_{_PATIENT_SCOPED_POLICY_SUFFIX} ON {table}")
        )
        bind.execute(text(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY"))
        bind.execute(text(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY"))
