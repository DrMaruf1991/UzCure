"""
v0.7.0 - Complete Missing Features (FIXED)
==========================================
Adds: Task Scheduling, Notifications, Gamification, Analytics, Adaptive Load
MEDICAL-GRADE: All operations are defensive (check before create/drop)

Revision ID: v070_complete_features
Revises: 61daa70c4a08
Create Date: 2026-01-20
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSON

revision = 'v070_complete_features'
down_revision = '61daa70c4a08'
branch_labels = None
depends_on = None


def table_exists(table_name):
    """Check if table exists in database."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return table_name in inspector.get_table_names()


def column_exists(table_name, column_name):
    """Check if column exists in table."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if table_name not in inspector.get_table_names():
        return False
    columns = [col['name'] for col in inspector.get_columns(table_name)]
    return column_name in columns


def index_exists(index_name):
    """Check if index exists."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for table_name in inspector.get_table_names():
        indexes = inspector.get_indexes(table_name)
        if any(idx['name'] == index_name for idx in indexes):
            return True
    return False


def upgrade():
    print("\n" + "="*50)
    print("v0.7.0 UPGRADE STARTING")
    print("="*50)

    # === 1. TASK SCHEDULING SYSTEM ===
    if not table_exists('task_schedules'):
        op.create_table('task_schedules',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id', ondelete='CASCADE'), nullable=False, index=True),
            sa.Column('plan_id', sa.Integer(), sa.ForeignKey('rehab_plans.id', ondelete='CASCADE'), nullable=False),
            sa.Column('plan_exercise_id', sa.Integer(), sa.ForeignKey('plan_exercises.id', ondelete='CASCADE'), nullable=True),
            sa.Column('schedule_type', sa.String(20), nullable=False, server_default='daily'),
            sa.Column('days_of_week', JSON, nullable=True),
            sa.Column('preferred_time', sa.Time(), nullable=True),
            sa.Column('frequency_per_day', sa.Integer(), server_default='1'),
            sa.Column('auto_adjust_enabled', sa.Boolean(), server_default='false'),
            sa.Column('is_active', sa.Boolean(), server_default='true'),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now()),
        )
        print("  [+] Created task_schedules table")
    else:
        print("  [=] task_schedules already exists")

    # === 2. NOTIFICATION SYSTEM ===
    if not table_exists('notification_preferences'):
        op.create_table('notification_preferences',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), unique=True, nullable=False),
            sa.Column('push_enabled', sa.Boolean(), server_default='true'),
            sa.Column('sms_enabled', sa.Boolean(), server_default='false'),
            sa.Column('telegram_enabled', sa.Boolean(), server_default='false'),
            sa.Column('task_reminders', sa.Boolean(), server_default='true'),
            sa.Column('doctor_messages', sa.Boolean(), server_default='true'),
            sa.Column('quiet_hours_start', sa.Time(), nullable=True),
            sa.Column('quiet_hours_end', sa.Time(), nullable=True),
            sa.Column('fcm_token', sa.String(500), nullable=True),
            sa.Column('telegram_chat_id', sa.BigInteger(), nullable=True),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now()),
        )
        print("  [+] Created notification_preferences table")
    else:
        print("  [=] notification_preferences already exists")

    if not table_exists('notifications'):
        op.create_table('notifications',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True),
            sa.Column('title', sa.String(200), nullable=False),
            sa.Column('body', sa.Text(), nullable=False),
            sa.Column('notification_type', sa.String(50), nullable=False),
            sa.Column('priority', sa.String(20), server_default='normal'),
            sa.Column('reference_type', sa.String(50), nullable=True),
            sa.Column('reference_id', sa.Integer(), nullable=True),
            sa.Column('status', sa.String(20), server_default='pending'),
            sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('read_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        if not index_exists('ix_notifications_user_status'):
            op.create_index('ix_notifications_user_status', 'notifications', ['user_id', 'status'])
        print("  [+] Created notifications table")
    else:
        print("  [=] notifications already exists")

    # === 3. GAMIFICATION ===
    if not table_exists('patient_points'):
        op.create_table('patient_points',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id', ondelete='CASCADE'), unique=True, nullable=False, index=True),
            sa.Column('total_points', sa.Integer(), server_default='0'),
            sa.Column('weekly_points', sa.Integer(), server_default='0'),
            sa.Column('monthly_points', sa.Integer(), server_default='0'),
            sa.Column('current_streak', sa.Integer(), server_default='0'),
            sa.Column('longest_streak', sa.Integer(), server_default='0'),
            sa.Column('last_activity_date', sa.DateTime(timezone=True), nullable=True),
            sa.Column('level', sa.Integer(), server_default='1'),
            sa.Column('level_name', sa.String(50), server_default='Beginner'),
            sa.Column('points_to_next_level', sa.Integer(), server_default='100'),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now()),
        )
        print("  [+] Created patient_points table")
    else:
        print("  [=] patient_points already exists")

    # point_transactions - EXISTS IN MODEL BUT NOT IN MIGRATION!
    if not table_exists('point_transactions'):
        op.create_table('point_transactions',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id', ondelete='CASCADE'), nullable=False, index=True),
            sa.Column('points', sa.Integer(), nullable=False),
            sa.Column('reason', sa.String(100), nullable=False),
            sa.Column('description', sa.String(255), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        print("  [+] Created point_transactions table")
    else:
        print("  [=] point_transactions already exists")

    if not table_exists('badges'):
        op.create_table('badges',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('code', sa.String(50), unique=True, nullable=False),
            sa.Column('name', sa.String(100), nullable=False),
            sa.Column('description', sa.String(255), nullable=True),
            sa.Column('icon', sa.String(100), nullable=True),
            sa.Column('requirement_type', sa.String(50), nullable=False),
            sa.Column('requirement_value', sa.Integer(), nullable=False),
            sa.Column('points_reward', sa.Integer(), server_default='0'),
            sa.Column('is_active', sa.Boolean(), server_default='true'),
        )
        print("  [+] Created badges table")
    else:
        print("  [=] badges already exists")

    if not table_exists('patient_badges'):
        op.create_table('patient_badges',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id', ondelete='CASCADE'), nullable=False, index=True),
            sa.Column('badge_id', sa.Integer(), sa.ForeignKey('badges.id', ondelete='CASCADE'), nullable=False),
            sa.Column('earned_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column('notified', sa.Boolean(), server_default='false'),
        )
        print("  [+] Created patient_badges table")
    else:
        print("  [=] patient_badges already exists")

    # === 4. ANALYTICS TABLES ===
    if not table_exists('patient_analytics_daily'):
        op.create_table('patient_analytics_daily',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id', ondelete='CASCADE'), nullable=False),
            sa.Column('date', sa.Date(), nullable=False),
            sa.Column('tasks_assigned', sa.Integer(), server_default='0'),
            sa.Column('tasks_completed', sa.Integer(), server_default='0'),
            sa.Column('completion_rate', sa.Float(), nullable=True),
            sa.Column('pain_score_avg', sa.Float(), nullable=True),
            sa.Column('total_exercise_minutes', sa.Integer(), server_default='0'),
            sa.Column('points_earned', sa.Integer(), server_default='0'),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        if not index_exists('ix_analytics_daily_patient_date'):
            op.create_index('ix_analytics_daily_patient_date', 'patient_analytics_daily', ['patient_id', 'date'], unique=True)
        print("  [+] Created patient_analytics_daily table")
    else:
        print("  [=] patient_analytics_daily already exists")

    # === 5. ADAPTIVE LOAD FIELDS ===
    if not column_exists('daily_tasks', 'ai_adjusted'):
        op.add_column('daily_tasks', sa.Column('ai_adjusted', sa.Boolean(), server_default='false'))
    if not column_exists('daily_tasks', 'adjustment_reason'):
        op.add_column('daily_tasks', sa.Column('adjustment_reason', sa.String(200), nullable=True))
    if not column_exists('daily_tasks', 'original_sets'):
        op.add_column('daily_tasks', sa.Column('original_sets', sa.Integer(), nullable=True))
    if not column_exists('daily_tasks', 'original_reps'):
        op.add_column('daily_tasks', sa.Column('original_reps', sa.Integer(), nullable=True))

    if not column_exists('plan_exercises', 'auto_adjust_enabled'):
        op.add_column('plan_exercises', sa.Column('auto_adjust_enabled', sa.Boolean(), server_default='false'))
    if not column_exists('plan_exercises', 'min_sets'):
        op.add_column('plan_exercises', sa.Column('min_sets', sa.Integer(), nullable=True))
    if not column_exists('plan_exercises', 'max_sets'):
        op.add_column('plan_exercises', sa.Column('max_sets', sa.Integer(), nullable=True))
    print("  [+] Added adaptive load fields")

    # === 6. OFFLINE MODE FIELDS ===
    if not column_exists('daily_tasks', 'offline_completed'):
        op.add_column('daily_tasks', sa.Column('offline_completed', sa.Boolean(), server_default='false'))
    if not column_exists('daily_tasks', 'offline_sync_id'):
        op.add_column('daily_tasks', sa.Column('offline_sync_id', sa.String(100), nullable=True))
    if not column_exists('daily_tasks', 'synced_at'):
        op.add_column('daily_tasks', sa.Column('synced_at', sa.DateTime(timezone=True), nullable=True))
    print("  [+] Added offline mode fields")

    print("\n" + "="*50)
    print("v0.7.0 MIGRATION COMPLETED SUCCESSFULLY")
    print("="*50 + "\n")


def downgrade():
    """Defensive downgrade - checks existence before dropping."""
    print("\n" + "="*50)
    print("v0.7.0 DOWNGRADE STARTING")
    print("="*50)

    # Drop columns (defensive)
    if column_exists('daily_tasks', 'synced_at'):
        op.drop_column('daily_tasks', 'synced_at')
    if column_exists('daily_tasks', 'offline_sync_id'):
        op.drop_column('daily_tasks', 'offline_sync_id')
    if column_exists('daily_tasks', 'offline_completed'):
        op.drop_column('daily_tasks', 'offline_completed')

    if column_exists('plan_exercises', 'max_sets'):
        op.drop_column('plan_exercises', 'max_sets')
    if column_exists('plan_exercises', 'min_sets'):
        op.drop_column('plan_exercises', 'min_sets')
    if column_exists('plan_exercises', 'auto_adjust_enabled'):
        op.drop_column('plan_exercises', 'auto_adjust_enabled')

    if column_exists('daily_tasks', 'original_reps'):
        op.drop_column('daily_tasks', 'original_reps')
    if column_exists('daily_tasks', 'original_sets'):
        op.drop_column('daily_tasks', 'original_sets')
    if column_exists('daily_tasks', 'adjustment_reason'):
        op.drop_column('daily_tasks', 'adjustment_reason')
    if column_exists('daily_tasks', 'ai_adjusted'):
        op.drop_column('daily_tasks', 'ai_adjusted')
    print("  [-] Dropped adaptive/offline columns")

    # Drop tables (defensive - check before drop)
    if table_exists('patient_analytics_daily'):
        op.drop_table('patient_analytics_daily')
        print("  [-] Dropped patient_analytics_daily")

    if table_exists('patient_badges'):
        op.drop_table('patient_badges')
        print("  [-] Dropped patient_badges")

    if table_exists('badges'):
        op.drop_table('badges')
        print("  [-] Dropped badges")

    if table_exists('point_transactions'):
        op.drop_table('point_transactions')
        print("  [-] Dropped point_transactions")

    if table_exists('patient_points'):
        op.drop_table('patient_points')
        print("  [-] Dropped patient_points")

    if table_exists('notifications'):
        op.drop_table('notifications')
        print("  [-] Dropped notifications")

    if table_exists('notification_preferences'):
        op.drop_table('notification_preferences')
        print("  [-] Dropped notification_preferences")

    if table_exists('task_schedules'):
        op.drop_table('task_schedules')
        print("  [-] Dropped task_schedules")

    print("\n" + "="*50)
    print("v0.7.0 DOWNGRADE COMPLETED")
    print("="*50 + "\n")
