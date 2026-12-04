"""v969_doctor_notif_tiers — 4-tier notification policy + drop SMS/Telegram channels.

Changes:
  - notification_preferences:
      * drop columns: sms_enabled, telegram_enabled, telegram_chat_id
      * rename fcm_token -> push_token
      * add push_platform (varchar(8))
      * add tier1_enabled / tier2_enabled / tier3_enabled / tier4_enabled (bool, default True)
      * add mute_news / mute_clinical_cases / mute_eb_digest / mute_documentation / mute_expiration (bool, default False)
      * add digest_morning_time (default 09:00) / digest_evening_time (default 18:00)
  - create notification_coalesce_queue (tier 2 buffer, 15-min flush)
  - create notification_digest_queue (tier 3+4 buffer, 09:00 + 18:00 flush)
  - create notification_dedup_keys (window dedup guard)

SMS/Telegram channels removed entirely — OTP/auth SMS remains unaffected
(handled directly by sms_service, not notification_preferences).
"""
from alembic import op
import sqlalchemy as sa
from datetime import time as _time


revision = "v969_doctor_notif_tiers"
down_revision = "v968_medication_intake_status"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── notification_preferences ────────────────────────────────────────
    with op.batch_alter_table("notification_preferences") as batch:
        batch.drop_column("sms_enabled")
        batch.drop_column("telegram_enabled")
        batch.drop_column("telegram_chat_id")
        batch.alter_column("fcm_token", new_column_name="push_token")

    op.add_column(
        "notification_preferences",
        sa.Column("push_platform", sa.String(length=8), nullable=True),
    )

    # Tier toggles (default True). server_default for existing rows.
    for tier_col in ("tier1_enabled", "tier2_enabled", "tier3_enabled", "tier4_enabled"):
        op.add_column(
            "notification_preferences",
            sa.Column(tier_col, sa.Boolean(), nullable=False, server_default=sa.true()),
        )

    # Per-category mutes (default False).
    for mute_col in (
        "mute_news",
        "mute_clinical_cases",
        "mute_eb_digest",
        "mute_documentation",
        "mute_expiration",
    ):
        op.add_column(
            "notification_preferences",
            sa.Column(mute_col, sa.Boolean(), nullable=False, server_default=sa.false()),
        )

    # Digest slot defaults: 09:00 + 18:00.
    op.add_column(
        "notification_preferences",
        sa.Column(
            "digest_morning_time",
            sa.Time(),
            nullable=False,
            server_default=sa.text("'09:00:00'"),
        ),
    )
    op.add_column(
        "notification_preferences",
        sa.Column(
            "digest_evening_time",
            sa.Time(),
            nullable=False,
            server_default=sa.text("'18:00:00'"),
        ),
    )

    # ── notification_coalesce_queue ─────────────────────────────────────
    op.create_table(
        "notification_coalesce_queue",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_type", sa.String(length=50), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("reference_type", sa.String(length=50), nullable=True),
        sa.Column("reference_id", sa.Integer(), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_coalesce_user_created", "notification_coalesce_queue", ["user_id", "created_at"])
    op.create_index(
        "ix_notification_coalesce_queue_delivered_at",
        "notification_coalesce_queue",
        ["delivered_at"],
    )

    # ── notification_digest_queue ───────────────────────────────────────
    op.create_table(
        "notification_digest_queue",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("tier", sa.Integer(), nullable=False),
        sa.Column("category", sa.String(length=50), nullable=True),
        sa.Column("event_type", sa.String(length=50), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("reference_type", sa.String(length=50), nullable=True),
        sa.Column("reference_id", sa.Integer(), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_digest_user_tier_created", "notification_digest_queue", ["user_id", "tier", "created_at"])
    op.create_index(
        "ix_notification_digest_queue_delivered_at",
        "notification_digest_queue",
        ["delivered_at"],
    )

    # ── notification_dedup_keys ─────────────────────────────────────────
    op.create_table(
        "notification_dedup_keys",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_type", sa.String(length=50), nullable=False),
        sa.Column("ref_key", sa.String(length=120), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("user_id", "event_type", "ref_key", name="uq_dedup_user_event_ref"),
    )
    op.create_index("ix_dedup_expires", "notification_dedup_keys", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_dedup_expires", table_name="notification_dedup_keys")
    op.drop_table("notification_dedup_keys")

    op.drop_index("ix_notification_digest_queue_delivered_at", table_name="notification_digest_queue")
    op.drop_index("ix_digest_user_tier_created", table_name="notification_digest_queue")
    op.drop_table("notification_digest_queue")

    op.drop_index("ix_notification_coalesce_queue_delivered_at", table_name="notification_coalesce_queue")
    op.drop_index("ix_coalesce_user_created", table_name="notification_coalesce_queue")
    op.drop_table("notification_coalesce_queue")

    op.drop_column("notification_preferences", "digest_evening_time")
    op.drop_column("notification_preferences", "digest_morning_time")
    for col in (
        "mute_expiration",
        "mute_documentation",
        "mute_eb_digest",
        "mute_clinical_cases",
        "mute_news",
        "tier4_enabled",
        "tier3_enabled",
        "tier2_enabled",
        "tier1_enabled",
        "push_platform",
    ):
        op.drop_column("notification_preferences", col)

    with op.batch_alter_table("notification_preferences") as batch:
        batch.alter_column("push_token", new_column_name="fcm_token")
        batch.add_column(sa.Column("telegram_chat_id", sa.BigInteger(), nullable=True))
        batch.add_column(sa.Column("telegram_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.add_column(sa.Column("sms_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
