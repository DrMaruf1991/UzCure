"""v931: unique constraint on users.phone_hash + full_name_hash index

Revision ID: v931_users_phone_hash
Revises: v930_drop_orphaned_legacy_tables
Create Date: 2026-04-28

"""
from alembic import op
import sqlalchemy as sa

revision = 'v931_users_phone_hash'
down_revision = 'v930_drop_orphaned_legacy_tables'
branch_labels = None
depends_on = None


def upgrade():
    # Unique constraint on phone_hash (1 user per phone number)
    op.create_index(
        'uq_users_phone_hash',
        'users',
        ['phone_hash'],
        unique=True,
        postgresql_where=sa.text('phone_hash IS NOT NULL'),
    )
    # Index on full_name_hash for future search (currently no hash, add column)
    op.add_column('users', sa.Column('full_name_hash', sa.String(64), nullable=True))
    op.create_index('ix_users_full_name_hash', 'users', ['full_name_hash'])


def downgrade():
    op.drop_index('ix_users_full_name_hash', table_name='users')
    op.drop_column('users', 'full_name_hash')
    op.drop_index('uq_users_phone_hash', table_name='users')

