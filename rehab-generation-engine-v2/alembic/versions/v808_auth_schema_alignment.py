"""v808: auth schema alignment hardening

Revision ID: v808_auth_schema_alignment
Revises: v807_merge_v805_v806
Create Date: 2026-03-23
"""

from alembic import op
import sqlalchemy as sa


revision = "v808_auth_schema_alignment"
down_revision = "v807_merge_v805_v806"
branch_labels = None
depends_on = None


def _inspector():
    return sa.inspect(op.get_bind())


def _has_table(table_name: str) -> bool:
    return table_name in _inspector().get_table_names()


def _has_column(table_name: str, column_name: str) -> bool:
    if not _has_table(table_name):
        return False
    return column_name in {c["name"] for c in _inspector().get_columns(table_name)}


def _has_index(table_name: str, index_name: str) -> bool:
    if not _has_table(table_name):
        return False
    return index_name in {idx["name"] for idx in _inspector().get_indexes(table_name)}


def _safe_add_column(table_name: str, column: sa.Column) -> None:
    if _has_table(table_name) and not _has_column(table_name, column.name):
        op.add_column(table_name, column)


def _safe_create_index(index_name: str, table_name: str, columns: list[str], unique: bool = False) -> None:
    if _has_table(table_name) and not _has_index(table_name, index_name):
        op.create_index(index_name, table_name, columns, unique=unique)


def _align_users_auth_flags() -> None:
    if not _has_table("users"):
        return

    _safe_add_column("users", sa.Column("email_verified", sa.Boolean(), nullable=True, server_default=sa.text("false")))
    _safe_add_column("users", sa.Column("phone_verified", sa.Boolean(), nullable=True, server_default=sa.text("false")))

    if _has_column("users", "email_verified"):
        op.execute(sa.text("UPDATE users SET email_verified = false WHERE email_verified IS NULL"))
        with op.batch_alter_table("users") as batch_op:
            batch_op.alter_column("email_verified", existing_type=sa.Boolean(), nullable=False, server_default=sa.text("false"))

    if _has_column("users", "phone_verified"):
        op.execute(sa.text("UPDATE users SET phone_verified = false WHERE phone_verified IS NULL"))
        with op.batch_alter_table("users") as batch_op:
            batch_op.alter_column("phone_verified", existing_type=sa.Boolean(), nullable=False, server_default=sa.text("false"))


def _align_user_sessions() -> None:
    if not _has_table("user_sessions"):
        return

    _safe_add_column("user_sessions", sa.Column("token_hash", sa.String(length=256), nullable=True))
    _safe_add_column("user_sessions", sa.Column("device_info", sa.Text(), nullable=True))
    _safe_add_column("user_sessions", sa.Column("ip_address", sa.String(length=45), nullable=True))
    _safe_add_column("user_sessions", sa.Column("is_active", sa.Boolean(), nullable=True, server_default=sa.text("true")))
    _safe_add_column("user_sessions", sa.Column("created_at", sa.DateTime(timezone=True), nullable=True))
    _safe_add_column("user_sessions", sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))
    _safe_add_column("user_sessions", sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True))

    if _has_column("user_sessions", "token_hash") and _has_column("user_sessions", "refresh_token_hash"):
        op.execute(
            sa.text(
                """
                UPDATE user_sessions
                SET token_hash = refresh_token_hash
                WHERE token_hash IS NULL AND refresh_token_hash IS NOT NULL
                """
            )
        )

    if _has_column("user_sessions", "device_info") and _has_column("user_sessions", "device_label"):
        op.execute(
            sa.text(
                """
                UPDATE user_sessions
                SET device_info = device_label
                WHERE device_info IS NULL AND device_label IS NOT NULL
                """
            )
        )

    if _has_column("user_sessions", "device_info") and _has_column("user_sessions", "user_agent"):
        op.execute(
            sa.text(
                """
                UPDATE user_sessions
                SET device_info = user_agent
                WHERE device_info IS NULL AND user_agent IS NOT NULL
                """
            )
        )

    if _has_column("user_sessions", "ip_address") and _has_column("user_sessions", "ip"):
        op.execute(
            sa.text(
                """
                UPDATE user_sessions
                SET ip_address = ip
                WHERE ip_address IS NULL AND ip IS NOT NULL
                """
            )
        )

    if _has_column("user_sessions", "is_active"):
        op.execute(sa.text("UPDATE user_sessions SET is_active = true WHERE is_active IS NULL"))
        with op.batch_alter_table("user_sessions") as batch_op:
            batch_op.alter_column("is_active", existing_type=sa.Boolean(), nullable=False, server_default=sa.text("true"))

    _safe_create_index("ix_user_sessions_user_id", "user_sessions", ["user_id"])


def _align_pending_registrations() -> None:
    if not _has_table("pending_registrations"):
        return

    if _has_column("pending_registrations", "attempts"):
        op.execute(sa.text("UPDATE pending_registrations SET attempts = 0 WHERE attempts IS NULL"))
        with op.batch_alter_table("pending_registrations") as batch_op:
            batch_op.alter_column("attempts", existing_type=sa.Integer(), nullable=False, server_default=sa.text("0"))

    if _has_column("pending_registrations", "is_verified"):
        op.execute(sa.text("UPDATE pending_registrations SET is_verified = false WHERE is_verified IS NULL"))
        with op.batch_alter_table("pending_registrations") as batch_op:
            batch_op.alter_column("is_verified", existing_type=sa.Boolean(), nullable=False, server_default=sa.text("false"))

    if _has_column("pending_registrations", "phone"):
        op.execute(sa.text("DELETE FROM pending_registrations WHERE phone IS NULL"))
        with op.batch_alter_table("pending_registrations") as batch_op:
            batch_op.alter_column("phone", existing_type=sa.String(length=20), nullable=False)

    _safe_create_index("ix_pending_registrations_phone", "pending_registrations", ["phone"])


def upgrade() -> None:
    _align_users_auth_flags()
    _align_user_sessions()
    _align_pending_registrations()


def downgrade() -> None:
    # Alignment migration: keep downgrade non-destructive.
    pass
