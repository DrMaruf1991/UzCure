"""RLS Stage 2: harden the clinic-isolation policy against an empty session var

Stage 1 created the policy with `current_setting('app.clinic_id', true) IS NULL`.
A transaction-scoped SET LOCAL leaves an EMPTY STRING (not NULL) when cleared,
which would make the `::int` cast raise on the next query. apply_rls_policies()
now wraps the setting in NULLIF(..., '') so empty is treated as unset. This
migration simply re-applies the (idempotent) policies with the hardened
condition, so a database that already has the Stage-1 policy is upgraded.

Revision ID: v1000_rls_stage1_harden
Revises: v999_rls_stage1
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

revision = "v1000_rls_stage1_harden"
down_revision = "v999_rls_stage1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Idempotent DROP+CREATE with the hardened (NULLIF) condition. Postgres-only.
    apply_rls_policies(op.get_bind())


def downgrade() -> None:
    # No-op: the hardened policy is strictly safer than the Stage-1 form; there
    # is nothing to revert that v999's downgrade does not already handle.
    pass
