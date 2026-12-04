"""Retire the unused plaintext plan cache without discarding retained data."""
from alembic import op
import sqlalchemy as sa
revision = 'v1190_retire_plan_cache'
down_revision = 'v1189_locale_storage'
branch_labels = None
depends_on = None

def upgrade():
    bind = op.get_bind()
    if not sa.inspect(bind).has_table('plan_generation_cache'):
        return
    # Block concurrent legacy writes between the emptiness check and DROP.
    if bind.dialect.name == 'postgresql':
        bind.execute(sa.text('LOCK TABLE plan_generation_cache IN ACCESS EXCLUSIVE MODE'))
    if bind.execute(sa.text('SELECT 1 FROM plan_generation_cache LIMIT 1')).first():
        raise RuntimeError('Retired plan cache contains data; preserve it through an approved protected export before retirement')
    op.drop_table('plan_generation_cache')

def downgrade():
    # Restore exactly the schema v1189 had: the empty table and five indexes
    # v1015_create_model_only_tables created. upgrade() refuses to drop a
    # table that holds rows, so no retained data exists to restore, and no
    # model or code path writes to it after this revision.
    bind = op.get_bind()
    if sa.inspect(bind).has_table('plan_generation_cache'):
        return
    op.create_table(
        'plan_generation_cache',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('idempotency_key', sa.String(length=32), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('response_json', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=True),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_plan_cache_key_expires', 'plan_generation_cache', ['idempotency_key', 'expires_at'], unique=False)
    op.create_index(op.f('ix_plan_generation_cache_expires_at'), 'plan_generation_cache', ['expires_at'], unique=False)
    op.create_index(op.f('ix_plan_generation_cache_id'), 'plan_generation_cache', ['id'], unique=False)
    op.create_index(op.f('ix_plan_generation_cache_idempotency_key'), 'plan_generation_cache', ['idempotency_key'], unique=True)
    op.create_index(op.f('ix_plan_generation_cache_user_id'), 'plan_generation_cache', ['user_id'], unique=False)
