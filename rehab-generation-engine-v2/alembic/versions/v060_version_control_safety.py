"""
v0.6.0 - Version Control, Safety Validation & Video Binding
============================================================
Adds:
- Plan version control (version_number, parent_plan_id, is_current_version)
- Approval workflow (is_approved, approved_at, approved_by_id, approval_checklist)
- Red flags persistence (red_flags, stop_criteria, emergency_protocol)
- Clinical interpretation storage
- Video binding fields to daily_tasks
- Safety thresholds to plan_exercises
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSON

# revision identifiers
revision = 'v060_version_control_safety'
down_revision = 'v051_video_plan'
branch_labels = None
depends_on = None


def column_exists(table_name, column_name):
    """Check if column exists in table."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if table_name not in inspector.get_table_names():
        return False
    columns = [col['name'] for col in inspector.get_columns(table_name)]
    return column_name in columns


def upgrade():
    # =========================================================================
    # REHAB_PLANS - Version Control & Safety
    # =========================================================================
    
    # Version control fields
    if not column_exists('rehab_plans', 'version_number'):
        op.add_column('rehab_plans', sa.Column('version_number', sa.Float(), nullable=True, server_default='1.0'))
    
    if not column_exists('rehab_plans', 'parent_plan_id'):
        op.add_column('rehab_plans', sa.Column('parent_plan_id', sa.Integer(), sa.ForeignKey('rehab_plans.id'), nullable=True))
    
    if not column_exists('rehab_plans', 'is_current_version'):
        op.add_column('rehab_plans', sa.Column('is_current_version', sa.Boolean(), server_default='true', nullable=True))
    
    # Approval workflow fields
    if not column_exists('rehab_plans', 'is_approved'):
        op.add_column('rehab_plans', sa.Column('is_approved', sa.Boolean(), server_default='false', nullable=True))
    
    if not column_exists('rehab_plans', 'approved_at'):
        op.add_column('rehab_plans', sa.Column('approved_at', sa.DateTime(timezone=True), nullable=True))
    
    if not column_exists('rehab_plans', 'approved_by_id'):
        op.add_column('rehab_plans', sa.Column('approved_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True))
    
    if not column_exists('rehab_plans', 'approval_checklist'):
        op.add_column('rehab_plans', sa.Column('approval_checklist', JSON, nullable=True))
    
    # Red flags and safety fields
    if not column_exists('rehab_plans', 'red_flags'):
        op.add_column('rehab_plans', sa.Column('red_flags', JSON, nullable=True))
    
    if not column_exists('rehab_plans', 'stop_criteria'):
        op.add_column('rehab_plans', sa.Column('stop_criteria', JSON, nullable=True))
    
    if not column_exists('rehab_plans', 'emergency_protocol'):
        op.add_column('rehab_plans', sa.Column('emergency_protocol', sa.Text(), nullable=True))
    
    # Clinical interpretation
    if not column_exists('rehab_plans', 'clinical_interpretation'):
        op.add_column('rehab_plans', sa.Column('clinical_interpretation', JSON, nullable=True))
    
    # AI tracking fields
    if not column_exists('rehab_plans', 'guideline_references'):
        op.add_column('rehab_plans', sa.Column('guideline_references', JSON, nullable=True))
    
    if not column_exists('rehab_plans', 'ai_provider'):
        op.add_column('rehab_plans', sa.Column('ai_provider', sa.String(50), nullable=True))
    
    if not column_exists('rehab_plans', 'ai_confidence_level'):
        op.add_column('rehab_plans', sa.Column('ai_confidence_level', sa.String(50), nullable=True))
    
    if not column_exists('rehab_plans', 'ai_raw_response'):
        op.add_column('rehab_plans', sa.Column('ai_raw_response', JSON, nullable=True))
    
    # Create indexes
    op.create_index('ix_rehab_plans_is_current_version', 'rehab_plans', ['is_current_version'], if_not_exists=True)
    op.create_index('ix_rehab_plans_is_approved', 'rehab_plans', ['is_approved'], if_not_exists=True)
    
    # =========================================================================
    # DAILY_TASKS - Video Binding & Red Flag Tracking
    # =========================================================================
    
    if not column_exists('daily_tasks', 'exercise_description'):
        op.add_column('daily_tasks', sa.Column('exercise_description', sa.Text(), nullable=True))
    
    if not column_exists('daily_tasks', 'exercise_video_url'):
        op.add_column('daily_tasks', sa.Column('exercise_video_url', sa.String(500), nullable=True))
    
    if not column_exists('daily_tasks', 'exercise_thumbnail_url'):
        op.add_column('daily_tasks', sa.Column('exercise_thumbnail_url', sa.String(500), nullable=True))
    
    if not column_exists('daily_tasks', 'video_source'):
        op.add_column('daily_tasks', sa.Column('video_source', sa.String(200), nullable=True))
    
    if not column_exists('daily_tasks', 'video_evidence_level'):
        op.add_column('daily_tasks', sa.Column('video_evidence_level', sa.String(20), nullable=True))
    
    if not column_exists('daily_tasks', 'stop_if_pain_exceeds'):
        op.add_column('daily_tasks', sa.Column('stop_if_pain_exceeds', sa.Integer(), server_default='7', nullable=True))
    
    if not column_exists('daily_tasks', 'precautions'):
        op.add_column('daily_tasks', sa.Column('precautions', sa.Text(), nullable=True))
    
    if not column_exists('daily_tasks', 'contraindications'):
        op.add_column('daily_tasks', sa.Column('contraindications', sa.Text(), nullable=True))
    
    if not column_exists('daily_tasks', 'red_flag_triggered'):
        op.add_column('daily_tasks', sa.Column('red_flag_triggered', sa.Boolean(), server_default='false', nullable=True))
    
    if not column_exists('daily_tasks', 'red_flag_reason'):
        op.add_column('daily_tasks', sa.Column('red_flag_reason', sa.String(300), nullable=True))
    
    if not column_exists('daily_tasks', 'red_flag_acknowledged'):
        op.add_column('daily_tasks', sa.Column('red_flag_acknowledged', sa.Boolean(), server_default='false', nullable=True))
    
    if not column_exists('daily_tasks', 'red_flag_acknowledged_at'):
        op.add_column('daily_tasks', sa.Column('red_flag_acknowledged_at', sa.DateTime(timezone=True), nullable=True))
    
    # Create index
    op.create_index('ix_daily_tasks_red_flag_triggered', 'daily_tasks', ['red_flag_triggered'], if_not_exists=True)
    
    # =========================================================================
    # PLAN_EXERCISES - Video & Safety Fields
    # =========================================================================
    
    if not column_exists('plan_exercises', 'video_url'):
        op.add_column('plan_exercises', sa.Column('video_url', sa.String(500), nullable=True))
    
    if not column_exists('plan_exercises', 'thumbnail_url'):
        op.add_column('plan_exercises', sa.Column('thumbnail_url', sa.String(500), nullable=True))
    
    if not column_exists('plan_exercises', 'video_source'):
        op.add_column('plan_exercises', sa.Column('video_source', sa.String(200), nullable=True))
    
    if not column_exists('plan_exercises', 'video_evidence_level'):
        op.add_column('plan_exercises', sa.Column('video_evidence_level', sa.String(20), nullable=True))
    
    if not column_exists('plan_exercises', 'exercise_video_id'):
        op.add_column('plan_exercises', sa.Column('exercise_video_id', sa.Integer(), sa.ForeignKey('exercise_videos.id'), nullable=True))
    
    if not column_exists('plan_exercises', 'stop_if_pain_exceeds'):
        op.add_column('plan_exercises', sa.Column('stop_if_pain_exceeds', sa.Integer(), server_default='7', nullable=True))
    
    if not column_exists('plan_exercises', 'precautions'):
        op.add_column('plan_exercises', sa.Column('precautions', sa.Text(), nullable=True))
    
    if not column_exists('plan_exercises', 'contraindications'):
        op.add_column('plan_exercises', sa.Column('contraindications', sa.Text(), nullable=True))
    
    print("    v0.6.0 migration completed - Version Control & Safety Validation")


def downgrade():
    # Remove indexes first
    op.drop_index('ix_daily_tasks_red_flag_triggered', 'daily_tasks', if_exists=True)
    op.drop_index('ix_rehab_plans_is_approved', 'rehab_plans', if_exists=True)
    op.drop_index('ix_rehab_plans_is_current_version', 'rehab_plans', if_exists=True)
    
    # Remove plan_exercises columns
    op.drop_column('plan_exercises', 'contraindications')
    op.drop_column('plan_exercises', 'precautions')
    op.drop_column('plan_exercises', 'stop_if_pain_exceeds')
    op.drop_column('plan_exercises', 'exercise_video_id')
    op.drop_column('plan_exercises', 'video_evidence_level')
    op.drop_column('plan_exercises', 'video_source')
    op.drop_column('plan_exercises', 'thumbnail_url')
    # plan_exercises.video_url is v051's column (dropped by v051's downgrade); dropping
    # it here stopped `alembic downgrade base` at v051 (E5).
    
    # Remove daily_tasks columns
    op.drop_column('daily_tasks', 'red_flag_acknowledged_at')
    op.drop_column('daily_tasks', 'red_flag_acknowledged')
    op.drop_column('daily_tasks', 'red_flag_reason')
    op.drop_column('daily_tasks', 'red_flag_triggered')
    op.drop_column('daily_tasks', 'contraindications')
    op.drop_column('daily_tasks', 'precautions')
    op.drop_column('daily_tasks', 'stop_if_pain_exceeds')
    op.drop_column('daily_tasks', 'video_evidence_level')
    op.drop_column('daily_tasks', 'video_source')
    op.drop_column('daily_tasks', 'exercise_thumbnail_url')
    op.drop_column('daily_tasks', 'exercise_video_url')
    op.drop_column('daily_tasks', 'exercise_description')
    
    # Remove rehab_plans columns
    op.drop_column('rehab_plans', 'ai_raw_response')
    op.drop_column('rehab_plans', 'ai_confidence_level')
    op.drop_column('rehab_plans', 'ai_provider')
    op.drop_column('rehab_plans', 'guideline_references')
    op.drop_column('rehab_plans', 'clinical_interpretation')
    op.drop_column('rehab_plans', 'emergency_protocol')
    op.drop_column('rehab_plans', 'stop_criteria')
    op.drop_column('rehab_plans', 'red_flags')
    op.drop_column('rehab_plans', 'approval_checklist')
    op.drop_column('rehab_plans', 'approved_by_id')
    op.drop_column('rehab_plans', 'approved_at')
    op.drop_column('rehab_plans', 'is_approved')
    op.drop_column('rehab_plans', 'is_current_version')
    op.drop_column('rehab_plans', 'parent_plan_id')
    op.drop_column('rehab_plans', 'version_number')
