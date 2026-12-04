"""v1075_device_lifecycle

Remote device lifecycle (v7 section 26D).

The point of these tables is not inventory. It is that a missing measurement
must be explainable by the equipment before it is attributed to the patient --
v7: "A connectivity or hardware failure must not automatically be classified as
patient non-adherence."

Every state that can genuinely be unknown is nullable, and that is deliberate.
A device that has never reported its battery has NULL, which the classifier
treats as "nothing is known", never as "battery fine".

Also adds provenance to observations: patient_vital_signs.device_id records
WHICH device produced a reading, and measurement_quality carries the device's
own quality flag. v7 requires "provenance for every observation" and
"measurement-quality flags"; neither existed.

Revision ID: v1075_device_lifecycle
Revises: v1074_generation_episode
"""

import sqlalchemy as sa
from alembic import op

revision = "v1075_device_lifecycle"
down_revision = "v1074_generation_episode"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "patient_devices",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "patient_id",
            sa.Integer(),
            sa.ForeignKey("patients.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "clinic_id",
            sa.Integer(),
            sa.ForeignKey("clinics.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("device_type", sa.String(length=40), nullable=False),
        sa.Column("manufacturer", sa.String(length=120), nullable=True),
        sa.Column("model", sa.String(length=120), nullable=True),
        sa.Column("serial_number", sa.String(length=256), nullable=True),
        sa.Column("platform_identifier", sa.String(length=160), nullable=True),
        sa.Column("firmware_version", sa.String(length=60), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False, server_default="registered"),
        sa.Column(
            "connectivity_state", sa.String(length=20), nullable=False, server_default="unknown"
        ),
        sa.Column("last_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("pairing_lost_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("battery_percent", sa.Integer(), nullable=True),
        sa.Column("battery_low", sa.Boolean(), nullable=True),
        sa.Column("last_calibrated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("calibration_due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("calibration_valid", sa.Boolean(), nullable=True),
        sa.Column(
            "registered_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("paired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("associated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retirement_reason", sa.Text(), nullable=True),
        sa.Column(
            "replaced_by_device_id",
            sa.Integer(),
            sa.ForeignKey("patient_devices.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "connectivity_state IN ('connected', 'disconnected', 'unknown')",
            name="ck_patient_device_connectivity",
        ),
        sa.CheckConstraint(
            "battery_percent IS NULL OR (battery_percent >= 0 AND battery_percent <= 100)",
            name="ck_patient_device_battery_range",
        ),
    )
    op.create_index("ix_patient_devices_patient_id", "patient_devices", ["patient_id"])
    op.create_index("ix_patient_devices_clinic_id", "patient_devices", ["clinic_id"])
    op.create_index("ix_patient_devices_device_type", "patient_devices", ["device_type"])
    op.create_index("ix_patient_devices_status", "patient_devices", ["status"])
    op.create_index(
        "ix_patient_devices_platform_identifier", "patient_devices", ["platform_identifier"]
    )
    op.create_index("ix_patient_devices_last_sync_at", "patient_devices", ["last_sync_at"])
    op.create_index("ix_patient_device_patient_status", "patient_devices", ["patient_id", "status"])

    op.create_table(
        "device_lifecycle_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "device_id",
            sa.Integer(),
            sa.ForeignKey("patient_devices.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "patient_id",
            sa.Integer(),
            sa.ForeignKey("patients.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("event", sa.String(length=30), nullable=False),
        sa.Column("from_status", sa.String(length=30), nullable=True),
        sa.Column("to_status", sa.String(length=30), nullable=True),
        sa.Column("actor_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "occurred_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index(
        "ix_device_lifecycle_events_device_id", "device_lifecycle_events", ["device_id"]
    )
    op.create_index(
        "ix_device_lifecycle_events_patient_id", "device_lifecycle_events", ["patient_id"]
    )
    op.create_index("ix_device_lifecycle_events_event", "device_lifecycle_events", ["event"])
    op.create_index(
        "ix_device_event_device_at", "device_lifecycle_events", ["device_id", "occurred_at"]
    )

    # Provenance for every observation (v7 26D). Nullable: readings taken by a
    # clinician by hand have no device, and NULL says exactly that rather than
    # pointing at an invented one.
    op.add_column(
        "patient_vital_signs",
        sa.Column("device_id", sa.Integer(), nullable=True),
    )
    op.add_column(
        "patient_vital_signs",
        sa.Column("measurement_quality", sa.String(length=20), nullable=True),
    )
    op.create_foreign_key(
        "fk_patient_vital_signs_device",
        "patient_vital_signs",
        "patient_devices",
        ["device_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_patient_vital_signs_device_id", "patient_vital_signs", ["device_id"])


def downgrade() -> None:
    op.drop_index("ix_patient_vital_signs_device_id", table_name="patient_vital_signs")
    op.drop_constraint("fk_patient_vital_signs_device", "patient_vital_signs", type_="foreignkey")
    op.drop_column("patient_vital_signs", "measurement_quality")
    op.drop_column("patient_vital_signs", "device_id")
    op.drop_table("device_lifecycle_events")
    op.drop_table("patient_devices")
