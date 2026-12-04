"""Close the two tenant tables that had no RLS policy.

Revision ID: v1089_rls_close_unaccounted_tenant_tables
Revises: v1088_plan_monitoring_rules

WHAT WAS WRONG, measured rather than assumed. The authenticated health probe on
production reported:

    tenant_tables 86 · covered 32 · uncovered 54 · documented_exceptions 52
    unaccounted_tables ['mdt_plan_change_proposals', 'plan_monitoring_rules']
    coverage_pct 97.7 · fully_covered false

"Unaccounted" means the table is tenant-scoped, carries no policy, and is not on
the documented-exception list. Both rows types are per-patient clinical records,
so without a policy they were readable across clinics by any query that forgot
its own clinic filter — which is the entire failure mode RLS exists to backstop.

WHY TWO DIFFERENT FAMILIES. They do not have the same shape, and giving them the
same policy would have been a guess:

  * plan_monitoring_rules  — patient_id AND clinic_id, both NOT NULL
    (app/models/plan_monitoring_rule.py). It is a plan-version-scoped monitoring
    prescription belonging to one patient at one clinic, and nothing about it
    crosses organisations. Direct clinic isolation is available and is the most
    restrictive correct shape, so it joins _RLS_TABLES_STAGE2.

  * mdt_plan_change_proposals — patient_id NOT NULL and **no clinic_id column at
    all** (app/models/mdt_coordination.py; the constructor in
    api/endpoints/mdt_coordination.py sets no clinic either). A direct clinic_id
    policy is therefore not available to it. The clinic is derived from the
    patients row instead, exactly as nurse_visits does, so it joins
    RLS_PATIENT_SCOPED_TABLES.

    It is deliberately NOT in the recipient-scoped family: a proposal names a
    proposer and an approver, but its SUBJECT is the patient, and the patient is
    what fixes the clinic boundary.

NON-BREAKING BY CONSTRUCTION. Both helpers emit the project's standard
allow-when-unset policy: with app.clinic_id unset the predicate is true and the
table behaves exactly as it does today. Enforcement switches on only where the
request lifecycle sets the GUC, and the fail-closed variant remains behind the
existing rls_strict flag. This widens the backstop; it changes no current
behaviour.

Idempotent: both helpers skip tables that are absent and re-create policies with
DROP POLICY IF EXISTS, so re-running is safe.
"""

from alembic import op
from sqlalchemy import text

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
_PATIENT_SCOPED_POLICY_SUFFIX = _frozen_module._PATIENT_SCOPED_POLICY_SUFFIX
_POLICY_SUFFIX = _frozen_module._POLICY_SUFFIX
apply_patient_scoped_rls_policies = _frozen_module.apply_patient_scoped_rls_policies
apply_rls_policies = _frozen_module.apply_rls_policies

revision = "v1089_rls_close_unaccounted_tenant_tables"
down_revision = "v1088_plan_monitoring_rules"
branch_labels = None
depends_on = None

# Only the two tables this revision is responsible for; the helpers are
# whole-surface and idempotent, but the downgrade must not strip policies that
# earlier revisions own.
_DIRECT = ("plan_monitoring_rules",)
_VIA_PATIENT = ("mdt_plan_change_proposals",)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        # RLS is Postgres-only; the SQLite test engine is a deliberate no-op.
        return
    # Both are whole-surface and idempotent: they re-assert every table in their
    # family, which also repairs any policy that drifted.
    apply_rls_policies(bind)
    apply_patient_scoped_rls_policies(bind)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for table, suffix in [
        *((t, _POLICY_SUFFIX) for t in _DIRECT),
        *((t, _PATIENT_SCOPED_POLICY_SUFFIX) for t in _VIA_PATIENT),
    ]:
        if bind.execute(text("SELECT to_regclass(:t)"), {"t": table}).scalar() is None:
            continue
        bind.execute(text(f"DROP POLICY IF EXISTS {table}_{suffix} ON {table}"))
        bind.execute(text(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY"))
        bind.execute(text(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY"))
