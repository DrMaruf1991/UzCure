"""MED-11: Create audit_logs table
Revision ID: v098_med11_audit_logs
Revises: v097_med02_startup_ddl
Create Date: 2026-02-25
"""
from alembic import op
import sqlalchemy as sa
revision = "v098_med11_audit_logs"
down_revision = "v097_med02_startup_ddl"
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("audit_logs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("timestamp", sa.DateTime(), index=True),
        sa.Column("event_type", sa.String(100), nullable=False, index=True),
        sa.Column("actor_id", sa.Integer(), index=True),
        sa.Column("actor_role", sa.String(50)),
        sa.Column("resource_type", sa.String(100)),
        sa.Column("resource_id", sa.String(100)),
        sa.Column("action", sa.String(50), nullable=False),
        sa.Column("detail", sa.Text()),
        sa.Column("ip_address", sa.String(45)),
        sa.Column("success", sa.String(10), server_default="true"),
    )
    op.create_index("idx_audit_actor_time", "audit_logs", ["actor_id", "timestamp"])
    op.create_index("idx_audit_resource", "audit_logs", ["resource_type", "resource_id"])

def downgrade():
    op.drop_table("audit_logs")
