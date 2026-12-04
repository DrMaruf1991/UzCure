"""Merge the password-reset line (production) with the evidence-scope line.

Production and staging both sit on ``v1101_merge_v1100_password_reset``; the
local line added ``v1101_retire_wrong_scope_evidence_rows`` on top of
``v1100_assert_current_plan_index_valid``. This revision joins them so the
script directory has exactly one head again.
"""

revision = "v1102_merge_password_reset_evidence_scope"
down_revision = (
    "v1101_merge_v1100_password_reset",
    "v1101_retire_wrong_scope_evidence_rows",
)
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
