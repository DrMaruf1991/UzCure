"""merge the two v999 heads (ai_audit_hash_chain + rls_stage1) into one

Both v999_ai_audit_hash_chain and v999_rls_stage1 were authored off the same
parent (v998_quarantined_uploads) in separate work passes, creating two alembic
heads. start.sh runs `alembic upgrade heads` (plural) so deploys were unaffected,
but a fork makes `alembic upgrade head` (singular) ambiguous and is untidy. This
is a pure merge point: it applies NO schema changes, it only reunites the chain
to a single head so the migration graph is linear again.

Revision ID: v1001_merge_heads
Revises: v1000_rls_stage1_harden, v999_ai_audit_hash_chain
Create Date: 2026-06-13
"""
from typing import Sequence, Union

# revision identifiers, used by Alembic.
revision: str = "v1001_merge_heads"
down_revision: Union[str, Sequence[str], None] = (
    "v1000_rls_stage1_harden",
    "v999_ai_audit_hash_chain",
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """No-op: merge point only (reunites two heads; no DDL)."""
    pass


def downgrade() -> None:
    """No-op: splitting back into two heads requires no DDL."""
    pass
