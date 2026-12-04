"""v819: Add constraint violation columns to evidence_ledger

Revision ID: v819_evidence_ledger_violations
Revises: v818_ai_support_chat
Create Date: 2026-03-28 06:40:00

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = 'v819_evidence_ledger_violations'
down_revision = 'v818_ai_support_chat'
branch_labels = None
depends_on = None


def column_exists(table_name: str, column_name: str) -> bool:
    """Check if column exists in table."""
    conn = op.get_bind()
    result = conn.execute(sa.text("""
        SELECT EXISTS (
            SELECT 1 FROM information_schema.columns 
            WHERE table_name = :table AND column_name = :column
        )
    """), {"table": table_name, "column": column_name})
    return result.scalar()


def upgrade() -> None:
    """Add missing constraint violation columns to evidence_ledger."""
    
    # constraint_violations - JSON column for structured violation events
    if not column_exists('evidence_ledger', 'constraint_violations'):
        op.add_column('evidence_ledger', 
            sa.Column('constraint_violations', postgresql.JSON(), nullable=True))
    
    # pgx_alerts - pharmacogenomic advisories
    if not column_exists('evidence_ledger', 'pgx_alerts'):
        op.add_column('evidence_ledger',
            sa.Column('pgx_alerts', postgresql.JSON(), nullable=True))
    
    # violation_count - quick filter for plans with violations
    if not column_exists('evidence_ledger', 'violation_count'):
        op.add_column('evidence_ledger',
            sa.Column('violation_count', sa.Integer(), nullable=True, server_default='0'))
    
    # worst_violation_severity - RED/ORANGE/YELLOW for quick triage
    if not column_exists('evidence_ledger', 'worst_violation_severity'):
        op.add_column('evidence_ledger',
            sa.Column('worst_violation_severity', sa.String(10), nullable=True))
    
    # table_versions_used - track which table versions were used
    if not column_exists('evidence_ledger', 'table_versions_used'):
        op.add_column('evidence_ledger',
            sa.Column('table_versions_used', postgresql.JSON(), nullable=True))


def downgrade() -> None:
    """Remove constraint violation columns from evidence_ledger."""
    op.drop_column('evidence_ledger', 'table_versions_used')
    op.drop_column('evidence_ledger', 'worst_violation_severity')
    op.drop_column('evidence_ledger', 'violation_count')
    op.drop_column('evidence_ledger', 'pgx_alerts')
    op.drop_column('evidence_ledger', 'constraint_violations')
