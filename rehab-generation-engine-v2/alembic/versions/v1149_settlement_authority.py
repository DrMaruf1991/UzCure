"""Bind historical technical settlement events to privileged SQL writers."""

import sqlalchemy as sa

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


revision = "v1149_settlement_authority"
down_revision = "v1148_paid_call_reservation_identity"
branch_labels = None
depends_on = None


def upgrade():
    _frozen_module = _frozen("settlement_authority_20261005")
    SQL_V1149 = _frozen_module.SQL_V1149
    install_generation_settlement_authority = _frozen_module.install_generation_settlement_authority

    # Existing events remain unattested. Never manufacture operator authority.
    op.add_column(
        "plan_generation_events", sa.Column("settlement_db_role", sa.String(63), nullable=True)
    )
    op.add_column(
        "plan_generation_events", sa.Column("settlement_session_role", sa.String(63), nullable=True)
    )
    install_generation_settlement_authority(op.get_bind(), SQL_V1149)


def downgrade():
    _frozen_module = _frozen("settlement_authority_20261005")
    remove_generation_settlement_authority = _frozen_module.remove_generation_settlement_authority

    remove_generation_settlement_authority(op.get_bind())
    op.drop_column("plan_generation_events", "settlement_session_role")
    op.drop_column("plan_generation_events", "settlement_db_role")
