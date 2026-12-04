"""Merge the production v1100 line with the password-reset-token line."""

revision = "v1101_merge_v1100_password_reset"
down_revision = (
    "v1100_assert_current_plan_index_valid",
    "v1099_password_reset_tokens",
)
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
