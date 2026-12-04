"""Require clinic context for the website API's runtime database role.

Mobile uses a different principal; its deployment and policies are unchanged.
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


revision = "v1145_api_rls_context_guard"
down_revision = "v1144_plan_call_reason"
branch_labels = None
depends_on = None


def upgrade():
    _frozen_module = _frozen("rls_context_guard_20261005")
    apply_api_context_guards = _frozen_module.apply_api_context_guards
    apply_api_context_guards(op.get_bind())


def downgrade():
    _frozen_module = _frozen("rls_context_guard_20261005")
    apply_api_context_guards = _frozen_module.apply_api_context_guards
    apply_api_context_guards(op.get_bind(), drop=True)
