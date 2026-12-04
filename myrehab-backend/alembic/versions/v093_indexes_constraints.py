"""Add missing indexes and constraints

Revision ID: v093_indexes_constraints
Revises: v092_missing_models
Create Date: 2026-01-24

D-01: Add missing unique constraints
D-03: Add missing indexes on foreign keys
"""
from alembic import op
import sqlalchemy as sa

revision = 'v093_indexes_constraints'
down_revision = 'v092_missing_models'
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    def has_table(table_name: str) -> bool:
        return table_name in inspector.get_table_names()

    def has_column(table_name: str, column_name: str) -> bool:
        if not has_table(table_name):
            return False
        return column_name in {c['name'] for c in inspector.get_columns(table_name)}

    # D-01: Add unique constraint on doctor_patient to prevent duplicates
    if 'doctor_patients' in inspector.get_table_names():
        existing_constraints = [c['name'] for c in inspector.get_unique_constraints('doctor_patients')]
        if 'uq_doctor_patient' not in existing_constraints:
            op.create_unique_constraint('uq_doctor_patient', 'doctor_patients', ['doctor_id', 'patient_id'])

    # D-03: Add indexes on frequently queried foreign keys
    indexes_to_create = [
        ('ix_daily_logs_patient_id', 'daily_logs', ['patient_id']),
        ('ix_daily_logs_plan_id', 'daily_logs', ['plan_id']),
        ('ix_daily_tasks_patient_id', 'daily_tasks', ['patient_id']),
        ('ix_daily_tasks_plan_id', 'daily_tasks', ['plan_id']),
        ('ix_baseline_assessments_patient_id', 'baseline_assessments', ['patient_id']),
        ('ix_rehab_plans_patient_id', 'rehab_plans', ['patient_id']),
        ('ix_rehab_plans_doctor_id', 'rehab_plans', ['doctor_id']),
        ('ix_plan_exercises_plan_id', 'plan_exercises', ['plan_id']),
        ('ix_alerts_patient_id', 'alerts', ['patient_id']),
        ('ix_alerts_doctor_id', 'alerts', ['doctor_id']),
        ('ix_messages_sender_id', 'messages', ['sender_id']),
        ('ix_messages_receiver_id', 'messages', ['receiver_id']),
        ('ix_notifications_user_id', 'notifications', ['user_id']),
    ]

    for index_name, table_name, columns in indexes_to_create:
        if has_table(table_name) and all(has_column(table_name, col) for col in columns):
            op.create_index(index_name, table_name, columns, if_not_exists=True)


def downgrade() -> None:
    indexes_to_drop = [
        ('ix_notifications_user_id', 'notifications'),
        ('ix_messages_receiver_id', 'messages'),
        ('ix_messages_sender_id', 'messages'),
        ('ix_alerts_doctor_id', 'alerts'),
        ('ix_alerts_patient_id', 'alerts'),
        ('ix_plan_exercises_plan_id', 'plan_exercises'),
        ('ix_rehab_plans_doctor_id', 'rehab_plans'),
        ('ix_rehab_plans_patient_id', 'rehab_plans'),
        ('ix_baseline_assessments_patient_id', 'baseline_assessments'),
        ('ix_daily_tasks_plan_id', 'daily_tasks'),
        ('ix_daily_tasks_patient_id', 'daily_tasks'),
        ('ix_daily_logs_plan_id', 'daily_logs'),
        ('ix_daily_logs_patient_id', 'daily_logs'),
    ]

    for index_name, table_name in indexes_to_drop:
        op.drop_index(index_name, table_name, if_exists=True)

    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if 'doctor_patients' in inspector.get_table_names():
        existing_constraints = [c['name'] for c in inspector.get_unique_constraints('doctor_patients')]
        if 'uq_doctor_patient' in existing_constraints:
            op.drop_constraint('uq_doctor_patient', 'doctor_patients')
