"""Remote device lifecycle — v7 section 26D.

    "Remote physiological monitoring must manage the DEVICE LIFECYCLE, not only
     store measurements."

    "A connectivity or hardware failure MUST NOT automatically be classified as
     patient non-adherence. Device failure, communication failure, invalid
     measurement and true missed measurement require distinct states."

THE ONE THING THIS EXISTS TO PREVENT

A patient whose blood-pressure monitor lost its Bluetooth pairing looks exactly
like a patient who stopped taking their readings. If the system cannot tell
those apart it will tell a clinician the patient is non-adherent, and the
clinician will have a conversation about compliance with someone whose only
failing was a flat battery.

That misclassification is not a cosmetic problem. It changes how the patient is
treated, it erodes trust, and it hides a real device fault behind a false
behavioural explanation — so the fault never gets fixed either.

Hence the lifecycle columns below are not inventory bookkeeping. Each one
exists so that a gap in the data can be explained by the equipment before it is
attributed to the person:

    connectivity_state / last_sync_at   was the device even able to report?
    battery_low                         could it have taken a reading?
    calibration_valid / due             would the reading have meant anything?
    status                              is this device in service at all?

WHAT "UNKNOWN" MEANS HERE

Every state that can be genuinely unknown is allowed to be. A device that has
never reported its battery has `battery_percent = NULL`, and that is not read
as "battery fine". The classification service treats absent evidence as absent,
never as evidence of adherence or of failure.
"""

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.sql import func

from app.core.encryption import EncryptedString
from app.db.database import Base

# The conceptual lifecycle v7 names:
#   registered -> paired -> patient-associated -> active ->
#   connectivity degraded / battery low / calibration due or invalid ->
#   recovered/recalibrated -> replaced/retired
#
# `active` is the steady state. The degraded states are not a separate branch of
# the lifecycle so much as reasons a device in service cannot be relied on right
# now, which is exactly what the gap classifier needs to know.
DEVICE_REGISTERED = "registered"
DEVICE_PAIRED = "paired"
DEVICE_ASSOCIATED = "patient_associated"
DEVICE_ACTIVE = "active"
DEVICE_CONNECTIVITY_DEGRADED = "connectivity_degraded"
DEVICE_BATTERY_LOW = "battery_low"
DEVICE_CALIBRATION_DUE = "calibration_due"
DEVICE_CALIBRATION_INVALID = "calibration_invalid"
DEVICE_REPLACED = "replaced"
DEVICE_RETIRED = "retired"
DEVICE_LOST = "lost"

DEVICE_STATUSES: frozenset[str] = frozenset(
    {
        DEVICE_REGISTERED,
        DEVICE_PAIRED,
        DEVICE_ASSOCIATED,
        DEVICE_ACTIVE,
        DEVICE_CONNECTIVITY_DEGRADED,
        DEVICE_BATTERY_LOW,
        DEVICE_CALIBRATION_DUE,
        DEVICE_CALIBRATION_INVALID,
        DEVICE_REPLACED,
        DEVICE_RETIRED,
        DEVICE_LOST,
    }
)

# States in which the device cannot be expected to produce a usable reading.
# A gap during any of these belongs to the equipment, not the patient.
IMPAIRED_STATUSES: frozenset[str] = frozenset(
    {
        DEVICE_CONNECTIVITY_DEGRADED,
        DEVICE_BATTERY_LOW,
        DEVICE_CALIBRATION_INVALID,
        DEVICE_LOST,
        DEVICE_REPLACED,
        DEVICE_RETIRED,
    }
)

# In service: associated with a patient and expected to report.
IN_SERVICE_STATUSES: frozenset[str] = frozenset({DEVICE_ACTIVE, DEVICE_CALIBRATION_DUE})

CONNECTIVITY_CONNECTED = "connected"
CONNECTIVITY_DISCONNECTED = "disconnected"
# Not a synonym for disconnected. It means nobody has told us, and it must
# never be read as either working or broken.
CONNECTIVITY_UNKNOWN = "unknown"


class PatientDevice(Base):
    """A physical monitoring device and the state it is currently in."""

    __tablename__ = "patient_devices"
    __table_args__ = (
        CheckConstraint(
            "connectivity_state IN ('connected', 'disconnected', 'unknown')",
            name="ck_patient_device_connectivity",
        ),
        CheckConstraint(
            "battery_percent IS NULL OR (battery_percent >= 0 AND battery_percent <= 100)",
            name="ck_patient_device_battery_range",
        ),
        Index("ix_patient_device_patient_status", "patient_id", "status"),
    )

    id = Column(Integer, primary_key=True)
    # Null before the device is associated: a device exists in a clinic's
    # inventory before it belongs to anybody.
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="SET NULL"), nullable=True, index=True
    )
    clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=False, index=True
    )

    # --- identity ---------------------------------------------------------
    device_type = Column(String(40), nullable=False, index=True)
    manufacturer = Column(String(120), nullable=True)
    model = Column(String(120), nullable=True)
    # A serial number identifies a specific object issued to a specific person,
    # so it is treated as identifying and encrypted at rest.
    serial_number = Column(EncryptedString(256), nullable=True)
    platform_identifier = Column(String(160), nullable=True, index=True)
    firmware_version = Column(String(60), nullable=True)

    status = Column(String(30), nullable=False, default=DEVICE_REGISTERED, index=True)

    # --- connectivity -----------------------------------------------------
    connectivity_state = Column(String(20), nullable=False, default=CONNECTIVITY_UNKNOWN)
    # The last time data actually arrived. This is the single most useful fact
    # for deciding whether a gap is the patient or the equipment.
    last_sync_at = Column(DateTime(timezone=True), nullable=True, index=True)
    last_seen_at = Column(DateTime(timezone=True), nullable=True)
    pairing_lost_at = Column(DateTime(timezone=True), nullable=True)

    # --- power ------------------------------------------------------------
    # NULL means the device has never reported it. Not "fine".
    battery_percent = Column(Integer, nullable=True)
    battery_low = Column(Boolean, nullable=True)

    # --- calibration ------------------------------------------------------
    last_calibrated_at = Column(DateTime(timezone=True), nullable=True)
    calibration_due_at = Column(DateTime(timezone=True), nullable=True)
    # NULL where the device type has no calibration concept, which is different
    # from a device whose calibration is known to be bad.
    calibration_valid = Column(Boolean, nullable=True)

    # --- lifecycle --------------------------------------------------------
    registered_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    paired_at = Column(DateTime(timezone=True), nullable=True)
    associated_at = Column(DateTime(timezone=True), nullable=True)
    retired_at = Column(DateTime(timezone=True), nullable=True)
    retirement_reason = Column(Text, nullable=True)
    replaced_by_device_id = Column(
        Integer, ForeignKey("patient_devices.id", ondelete="SET NULL"), nullable=True
    )

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


# What happened to a device's relationship with a patient. Kept as history
# because "who was this device issued to in March" is a provenance question
# about the readings it produced, not a current-state question.
DEVICE_EVENT_REGISTERED = "registered"
DEVICE_EVENT_PAIRED = "paired"
DEVICE_EVENT_ASSOCIATED = "associated"
DEVICE_EVENT_DISASSOCIATED = "disassociated"
DEVICE_EVENT_STATUS_CHANGED = "status_changed"
DEVICE_EVENT_CALIBRATED = "calibrated"
DEVICE_EVENT_REPLACED = "replaced"
DEVICE_EVENT_RETIRED = "retired"
DEVICE_EVENT_LOST = "lost"


class DeviceLifecycleEvent(Base):
    """One recorded change in a device's life.

    Association history is explicitly required by v7. Without it, a reading
    taken in March cannot be attributed to the patient who held the device
    then, only to whoever holds it now — which is how one person's blood
    pressure ends up in another person's record.
    """

    __tablename__ = "device_lifecycle_events"
    __table_args__ = (Index("ix_device_event_device_at", "device_id", "occurred_at"),)

    id = Column(Integer, primary_key=True)
    device_id = Column(
        Integer, ForeignKey("patient_devices.id", ondelete="CASCADE"), nullable=False, index=True
    )
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="SET NULL"), nullable=True, index=True
    )
    event = Column(String(30), nullable=False, index=True)
    from_status = Column(String(30), nullable=True)
    to_status = Column(String(30), nullable=True)
    actor_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    reason = Column(Text, nullable=True)
    occurred_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
