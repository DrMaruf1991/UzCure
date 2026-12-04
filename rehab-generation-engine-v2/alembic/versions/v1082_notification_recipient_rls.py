"""Protect notification rows by recipient and patient clinic membership.

Revision ID: v1082_notification_recipient_rls
Revises: v1081_drop_dead_user_clinic_columns

``notifications`` cannot use the ordinary patient-child policy: routine rows
may have no patient_id and every row has a recipient. ``caregiver_alerts`` also
names its recipient indirectly through caregiver_link_id. The Stage-4 policies
therefore require app.user_id to be the row recipient, require that recipient's
relationship to resolve to app.clinic_id and,
when a subject patient is present, require that patient to resolve there too.

Policy generation remains controlled by the existing ``rls_strict`` flag. In
strict mode missing context denies; trusted system jobs must use the explicit
app.bypass_rls marker. In permissive mode an unset clinic remains non-breaking.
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
RLS_RECIPIENT_SCOPED_TABLES = _frozen_module.RLS_RECIPIENT_SCOPED_TABLES
_RECIPIENT_SCOPED_POLICY_SUFFIX = _frozen_module._RECIPIENT_SCOPED_POLICY_SUFFIX
apply_recipient_scoped_rls_policies = _frozen_module.apply_recipient_scoped_rls_policies

revision = "v1082_notification_recipient_rls"
down_revision = "v1081_drop_dead_user_clinic_columns"
branch_labels = None
depends_on = None


def upgrade() -> None:
    apply_recipient_scoped_rls_policies(op.get_bind())


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for table in RLS_RECIPIENT_SCOPED_TABLES:
        if bind.execute(text("SELECT to_regclass(:t)"), {"t": table}).scalar() is None:
            continue
        bind.execute(
            text(f"DROP POLICY IF EXISTS {table}_{_RECIPIENT_SCOPED_POLICY_SUFFIX} ON {table}")
        )
        bind.execute(text(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY"))
        bind.execute(text(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY"))
