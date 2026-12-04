"""v0.5.1 - Add video_url, rehab_plan_id, exercise_videos table
Revision ID: v051_video_plan
Revises: v050_new_features
"""
from alembic import op
import sqlalchemy as sa

revision = 'v051_video_plan'
down_revision = 'v050_new_features'
branch_labels = None
depends_on = None


def table_exists(name):
    bind = op.get_bind()
    return name in sa.inspect(bind).get_table_names()


def column_exists(table, col):
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if table not in inspector.get_table_names():
        return False
    return col in [c['name'] for c in inspector.get_columns(table)]


def upgrade():
    # ── Pre-create tables that v051–v070 alter but that aren't created until
    #    v101_missing_tables.  All use IF NOT EXISTS so existing deployments
    #    (where these tables already exist) are unaffected.
    if not table_exists('exercise_videos'):
        op.create_table('exercise_videos',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('video_code', sa.String(50), unique=True, nullable=False),
            sa.Column('exercise_name', sa.String(200), nullable=False),
            sa.Column('target_area', sa.String(100), nullable=True),
            sa.Column('video_url', sa.String(500), nullable=False),
            sa.Column('thumbnail_url', sa.String(500), nullable=True),
            sa.Column('language', sa.String(10), server_default='en'),
            sa.Column('is_active', sa.Boolean(), server_default='true'),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )

    if not table_exists('plan_exercises'):
        op.create_table('plan_exercises',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('plan_id', sa.Integer(), sa.ForeignKey('rehab_plans.id', ondelete='CASCADE'), nullable=False),
            sa.Column('exercise_name', sa.String(200), nullable=False, server_default=''),
            sa.Column('exercise_id', sa.String(100), nullable=False, server_default=''),
            sa.Column('sets', sa.Integer(), server_default='3'),
            sa.Column('reps', sa.Integer(), server_default='10'),
            sa.Column('phase_number', sa.Integer(), server_default='1'),
            sa.Column('is_active', sa.Boolean(), server_default='true'),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )

    if not table_exists('daily_tasks'):
        op.create_table('daily_tasks',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id', ondelete='CASCADE'), nullable=False),
            sa.Column('plan_id', sa.Integer(), sa.ForeignKey('rehab_plans.id', ondelete='CASCADE'), nullable=False),
            sa.Column('plan_exercise_id', sa.Integer(), sa.ForeignKey('plan_exercises.id', ondelete='CASCADE'), nullable=False),
            sa.Column('scheduled_date', sa.Date(), nullable=False),
            sa.Column('exercise_name', sa.String(200), nullable=False, server_default=''),
            sa.Column('status', sa.String(20), server_default='pending'),
            sa.Column('is_completed', sa.Boolean(), server_default='false'),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )

    if not table_exists('rehab_phases'):
        op.create_table('rehab_phases',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('plan_id', sa.Integer(), sa.ForeignKey('rehab_plans.id', ondelete='CASCADE'), nullable=False),
            sa.Column('phase_number', sa.Integer(), nullable=False),
            sa.Column('phase_name', sa.String(100), nullable=False, server_default=''),
            sa.Column('is_current', sa.Boolean(), server_default='false'),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )

    # ── Original v051 operations (guarded for idempotency) ──────────────────
    if not column_exists('plan_exercises', 'video_url'):
        op.add_column('plan_exercises', sa.Column('video_url', sa.String(500), nullable=True))
    if not column_exists('plan_exercises', 'video_thumbnail'):
        op.add_column('plan_exercises', sa.Column('video_thumbnail', sa.String(500), nullable=True))
    if not column_exists('invite_tokens', 'rehab_plan_id'):
        op.add_column('invite_tokens', sa.Column('rehab_plan_id', sa.Integer(), nullable=True))


def downgrade():
    op.drop_column('invite_tokens', 'rehab_plan_id')
    op.drop_column('plan_exercises', 'video_thumbnail')
    op.drop_column('plan_exercises', 'video_url')
    op.drop_table('rehab_phases')
    op.drop_table('daily_tasks')
    op.drop_table('plan_exercises')
    op.drop_table('exercise_videos')
