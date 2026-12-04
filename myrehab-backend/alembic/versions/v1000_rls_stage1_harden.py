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

from app.db.rls import apply_rls_policies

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
