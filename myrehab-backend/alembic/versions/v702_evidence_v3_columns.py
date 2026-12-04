"""Add evidence layer v3 columns to evidence_ledger.

New columns:
  - pubmed_queries (JSON): Full PubMed search audit records
  - confidence_scores (JSON): Per-exercise confidence breakdown
  - delivery_decision (VARCHAR 20): AUTO_DELIVER/REVIEW_REQUIRED/WITHHELD/REJECTED
  - evidence_grade (VARCHAR 5): A/B/C/U from pubtype grading
  - normalized_confidence (NUMERIC 4,3): 0.000-1.000
  - previous_plan_hash (VARCHAR 64): Hash chain link
  - chain_position (INTEGER): Sequential chain position

Revision ID: v702_evidence_v3_columns
Revises: v701_merge_heads
Create Date: 2026-02-28
"""
from alembic import op
import sqlalchemy as sa


revision = 'v702_evidence_v3_columns'
down_revision = 'v701_merge_heads'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # v3.0 evidence quality columns
    op.add_column('evidence_ledger',
        sa.Column('pubmed_queries', sa.JSON(), nullable=True))
    op.add_column('evidence_ledger',
        sa.Column('confidence_scores', sa.JSON(), nullable=True))
    op.add_column('evidence_ledger',
        sa.Column('delivery_decision', sa.String(20), nullable=True))
    op.add_column('evidence_ledger',
        sa.Column('evidence_grade', sa.String(5), nullable=True))
    op.add_column('evidence_ledger',
        sa.Column('normalized_confidence', sa.Numeric(4, 3), nullable=True))

    # v3.0 hash chain columns
    op.add_column('evidence_ledger',
        sa.Column('previous_plan_hash', sa.String(64), nullable=True))
    op.add_column('evidence_ledger',
        sa.Column('chain_position', sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column('evidence_ledger', 'chain_position')
    op.drop_column('evidence_ledger', 'previous_plan_hash')
    op.drop_column('evidence_ledger', 'normalized_confidence')
    op.drop_column('evidence_ledger', 'evidence_grade')
    op.drop_column('evidence_ledger', 'delivery_decision')
    op.drop_column('evidence_ledger', 'confidence_scores')
    op.drop_column('evidence_ledger', 'pubmed_queries')