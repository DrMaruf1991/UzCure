"""Add indexes to foreign key columns

Revision ID: add_fk_indexes
Revises: 548d987cc461 
Create Date: 2024-02-04

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import text

# revision identifiers
revision = 'add_fk_indexes'
down_revision = '548d987cc461'
branch_labels = None
depends_on = None

def _safe_create_index(connection, index_name, table_name, column_name):
    """Create index only if the table exists."""
    result = connection.execute(text(
        "SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name=:t"
    ), {"t": table_name})
    if result.fetchone():
        connection.execute(text(
            f"CREATE INDEX IF NOT EXISTS {index_name} ON {table_name} ({column_name})"
        ))

def upgrade():
    conn = op.get_bind()
    _safe_create_index(conn, 'ix_plan_exercises_exercise_video_id', 'plan_exercises', 'exercise_video_id')
    _safe_create_index(conn, 'ix_universal_scales_patient_id', 'universal_scales', 'patient_id')
    _safe_create_index(conn, 'ix_universal_scales_assessed_by', 'universal_scales', 'assessed_by')
    _safe_create_index(conn, 'ix_certifications_verified_by', 'certifications', 'verified_by')
    _safe_create_index(conn, 'ix_adverse_events_patient_id', 'adverse_events', 'patient_id')
    _safe_create_index(conn, 'ix_adverse_events_plan_id', 'adverse_events', 'plan_id')
    _safe_create_index(conn, 'ix_adverse_events_exercise_id', 'adverse_events', 'exercise_id')
    _safe_create_index(conn, 'ix_adverse_events_task_id', 'adverse_events', 'task_id')
    _safe_create_index(conn, 'ix_messages_doctor_patient_id', 'messages', 'doctor_patient_id')
    _safe_create_index(conn, 'ix_messages_sender_id', 'messages', 'sender_id')

def downgrade():
    conn = op.get_bind()
    for idx in [
        'ix_plan_exercises_exercise_video_id', 'ix_universal_scales_patient_id',
        'ix_universal_scales_assessed_by', 'ix_certifications_verified_by',
        'ix_adverse_events_patient_id', 'ix_adverse_events_plan_id',
        'ix_adverse_events_exercise_id', 'ix_adverse_events_task_id',
        'ix_messages_doctor_patient_id', 'ix_messages_sender_id',
    ]:
        conn.execute(text(f"DROP INDEX IF EXISTS {idx}"))
