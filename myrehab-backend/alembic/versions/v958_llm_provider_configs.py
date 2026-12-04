"""v958: llm_provider_configs — admin-managed LLM provider chain.

Replaces hardcoded `PLAN_V2_MODEL`, `OPENAI_GENERATION_MODEL`,
`GEMINI_GENERATION_MODEL` env keys with a single DB table the admin can
edit at runtime. Each row is one provider (anthropic, openai, gemini, …)
with its API key (Fernet-encrypted), the model the plan generator should
ask for, an enable flag, and a priority that orders the failover chain
(priority 1 = primary, 2 = first fallback, etc.).

Schema:
    name              text PK     -- "anthropic", "openai", "gemini"
    display_name      text        -- "Anthropic Claude" (UI label)
    api_key_encrypted bytea       -- Fernet ciphertext of plaintext key
    default_model     text        -- model id sent to the provider
    base_url          text NULL   -- override (self-hosted, region, vNext)
    is_enabled        bool DEFAULT TRUE
    priority          int  DEFAULT 100  -- lower = earlier in fallback chain
    extra_config      jsonb NULL  -- per-provider knobs (region, timeout, …)
    created_at, updated_at

Revision ID: v958_llm_provider_configs
Revises: v957_encrypt_plan_generation_phi
Create Date: 2026-05-06
"""
import sqlalchemy as sa
from alembic import op


revision = "v958_llm_provider_configs"
down_revision = "v957_encrypt_plan_generation_phi"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "llm_provider_configs" in set(inspector.get_table_names()):
        return

    op.create_table(
        "llm_provider_configs",
        sa.Column("name", sa.String(length=50), primary_key=True),
        sa.Column("display_name", sa.String(length=100), nullable=False),
        sa.Column("api_key_encrypted", sa.LargeBinary(), nullable=True),
        sa.Column("default_model", sa.String(length=100), nullable=False),
        sa.Column("base_url", sa.String(length=255), nullable=True),
        sa.Column(
            "is_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column(
            "priority",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("100"),
        ),
        sa.Column(
            "extra_config",
            sa.dialects.postgresql.JSONB(),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "idx_llm_provider_configs_priority",
        "llm_provider_configs",
        ["is_enabled", "priority"],
    )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "llm_provider_configs" not in set(inspector.get_table_names()):
        return
    op.drop_index(
        "idx_llm_provider_configs_priority", table_name="llm_provider_configs"
    )
    op.drop_table("llm_provider_configs")
