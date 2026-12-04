"""Authoritative generation admission under tenant RLS.

Pre-deployment revision refinement: limits live in an operator-only private
schema, never in caller-selected authority. Upgrade creates no limits. Downgrade
removes the operational configuration; a later upgrade requires explicit
reprovisioning. Existing clinical rows and approvals are never changed.
"""

from alembic import op
from app.db.generation_admission import install_generation_admission, remove_generation_admission

revision = "v1146_generation_admission_bounds"
down_revision = "v1145_api_rls_context_guard"
branch_labels = None
depends_on = None


def upgrade():
    install_generation_admission(op.get_bind())


def downgrade():
    remove_generation_admission(op.get_bind())
