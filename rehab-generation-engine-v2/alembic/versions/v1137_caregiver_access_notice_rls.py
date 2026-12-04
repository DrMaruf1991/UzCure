"""Let a caregiver access notice outlive the link it is about.

Revision ID: v1137_caregiver_access_notice_rls
Revises: v1136_rehab_plans_is_current_version_default

``caregiver_alerts_clinic_isolation_via_recipient`` required the row's link to
be ``is_active``. A revocation notice is written against the very link it
deactivates, so that clause made the notice both unwritable and unreadable —
and "Kamola is told when you do", printed on the patient's Family access
screen, was false in exactly the case it promises to cover. On staging every
attempt died as an unhandled 500 (``InsufficientPrivilege``, 8 of 8 over seven
days); production never saw it only because the screen is not live there yet.

``caregiver_alert_filter`` is the application's one definition of what a
caregiver may read and already exempts the two access-notice types. This
re-applies the generated policy so the database backstop agrees with it. The
carve-out stays narrow: a CLINICAL alert on a revoked link remains hidden, and
clinic isolation is untouched.

Policy text comes from ``apply_recipient_scoped_rls_policies``, which drops and
recreates, so this is idempotent and needs no schema change.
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
apply_recipient_scoped_rls_policies = _frozen_module.apply_recipient_scoped_rls_policies

revision = "v1137_caregiver_access_notice_rls"
down_revision = "v1136_rehab_plans_is_current_version_default"
branch_labels = None
depends_on = None


def upgrade() -> None:
    apply_recipient_scoped_rls_policies(op.get_bind())


def downgrade() -> None:
    # The generator is the single source of the policy text, and it now emits
    # the carve-out. Re-running it is the only honest downgrade available:
    # restoring the stricter clause would re-break revocation notices, and
    # hand-writing the old SQL here would fork the definition this migration
    # exists to keep unified.
    apply_recipient_scoped_rls_policies(op.get_bind())
