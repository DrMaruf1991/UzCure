"""Merge disconnected Alembic heads.

v703 (evidence_v3_new_tables) is the end of the main chain.
v705 (11_bug_fixes) is the end of the orphan chain (v704 had down_revision=None).
This migration merges both into a single graph head.

Sprint 1 P0-3 FIX — zero DDL, merge only.

Revision ID: v706_merge_heads
Revises: v703_evidence_v3_new_tables, v705_11_bug_fixes
"""
from alembic import op
import sqlalchemy as sa

revision = "v706_merge_heads"
down_revision = ("v703_evidence_v3_new_tables", "v705_11_bug_fixes")
branch_labels = None
depends_on = None


def upgrade():
    # Merge-only migration. No schema changes.
    pass


def downgrade():
    # Merge-only migration. No schema changes.
    pass
