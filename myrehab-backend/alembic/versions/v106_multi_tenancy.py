"""
v106: Multi-tenancy — clinics table + clinic_id on core tables

Revision ID: v106_multi_tenancy
Revises: v097_cardiac_conditions
"""
from alembic import op
import sqlalchemy as sa

revision = 'v106_multi_tenancy'
down_revision = 'v097_cardiac_conditions'
branch_labels = None
depends_on = None


def _safe_add_column(table, column):
    """Add column only if it doesn't exist."""
    from sqlalchemy import inspect
    bind = op.get_bind()
    inspector = inspect(bind)
    if table not in inspector.get_table_names():
        return False
    columns = [c["name"] for c in inspector.get_columns(table)]
    if column.name not in columns:
        op.add_column(table, column)
        return True
    return False


def _safe_create_table(name, *columns, **kwargs):
    """Create table only if it doesn't exist."""
    from sqlalchemy import inspect
    bind = op.get_bind()
    inspector = inspect(bind)
    if name not in inspector.get_table_names():
        op.create_table(name, *columns, **kwargs)
        return True
    return False


def upgrade():
    # 1. Create clinics table
    _safe_create_table(
        'clinics',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('name', sa.String(200), nullable=False),
        sa.Column('slug', sa.String(100), unique=True, nullable=False),
        sa.Column('address', sa.Text(), nullable=True),
        sa.Column('city', sa.String(100), nullable=True),
        sa.Column('country', sa.String(100), server_default='UZ'),
        sa.Column('phone', sa.String(50), nullable=True),
        sa.Column('email', sa.String(200), nullable=True),
        sa.Column('license_number', sa.String(100), nullable=True),
        sa.Column('max_patients', sa.Integer(), server_default='500'),
        sa.Column('max_doctors', sa.Integer(), server_default='50'),
        sa.Column('is_active', sa.Boolean(), server_default=sa.text('true')),
        sa.Column('plan_tier', sa.String(50), server_default='standard'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    # 2. Insert default clinic
    op.execute("""
        INSERT INTO clinics (id, name, slug, country, plan_tier)
        VALUES (1, 'Default Clinic', 'default', 'UZ', 'standard')
        ON CONFLICT (id) DO NOTHING
    """)

    # 3. Add clinic_id to core tables (nullable for backward compat, default=1)
    CORE_TABLES = [
        'users', 'patients', 'doctors', 'rehab_plans',
        'daily_logs', 'alerts', 'baseline_assessments',
        'ai_audit_logs', 'invite_tokens',
    ]

    for table in CORE_TABLES:
        added = _safe_add_column(
            table,
            sa.Column('clinic_id', sa.Integer(),
                       sa.ForeignKey('clinics.id'), nullable=True,
                       server_default='1')
        )
        if added:
            # Backfill existing rows
            op.execute(f"UPDATE {table} SET clinic_id = 1 WHERE clinic_id IS NULL")
            # Create index for tenant queries
            op.create_index(f'ix_{table}_clinic_id', table, ['clinic_id'], if_not_exists=True)


def downgrade():
    CORE_TABLES = [
        'users', 'patients', 'doctors', 'rehab_plans',
        'daily_logs', 'alerts', 'baseline_assessments',
        'ai_audit_logs', 'invite_tokens',
    ]
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for table in CORE_TABLES:
        op.drop_index(f'ix_{table}_clinic_id', table, if_exists=True)
        if table in inspector.get_table_names():
            existing_cols = [c['name'] for c in inspector.get_columns(table)]
            if 'clinic_id' in existing_cols:
                op.drop_column(table, 'clinic_id')
    op.drop_table('clinics')
