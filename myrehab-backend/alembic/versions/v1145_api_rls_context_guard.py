"""Require clinic context for the website API's runtime database role.

Mobile uses a different principal; its deployment and policies are unchanged.
"""
from alembic import op

revision = "v1145_api_rls_context_guard"
down_revision = "v1144_plan_call_reason"
branch_labels = None
depends_on = None


def upgrade():
    from app.db.rls_context_guard import apply_api_context_guards
    apply_api_context_guards(op.get_bind())


def downgrade():
    from app.db.rls_context_guard import apply_api_context_guards
    apply_api_context_guards(op.get_bind(), drop=True)
