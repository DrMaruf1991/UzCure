"""Backfill the indexed notification-to-patient relationship.

Revision ID: v1069_notification_patient_id_backfill
Revises: v1068_daily_task_actual_duration

The patient relationship was historically stored in ``template_params``.
v994 added the FK column but deliberately did not migrate existing values, and
several canonical writers continued to omit it.  Only numeric identifiers that
still reference a real patient are copied, so malformed or stale JSON cannot
break the foreign-key constraint.
"""

from alembic import op

revision = "v1069_notification_patient_id_backfill"
down_revision = "v1068_daily_task_actual_duration"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE notifications AS notification
        SET patient_id = patient.id
        FROM patients AS patient
        WHERE notification.patient_id IS NULL
          AND notification.template_params ? 'patient_id'
          AND notification.template_params ->> 'patient_id' ~ '^[0-9]+$'
          AND patient.id = (notification.template_params ->> 'patient_id')::integer
        """
    )


def downgrade() -> None:
    # This is a relationship repair. Clearing the column would discard valid
    # patient links written after this migration and is therefore unsafe.
    pass
