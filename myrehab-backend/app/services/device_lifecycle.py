"""Explaining a missing measurement without blaming the patient for it (v7 26D).

    "A connectivity or hardware failure MUST NOT automatically be classified as
     patient non-adherence. Device failure, communication failure, invalid
     measurement and true missed measurement require distinct states."

THE ASYMMETRY THAT SHAPES THIS MODULE

These five outcomes are not equally safe to get wrong.

Calling a real device fault "non-adherence" tells a clinician something untrue
about a person. It leads to a conversation about compliance with a patient who
did nothing wrong, and it hides the fault so nobody fixes the device either.

Calling real non-adherence "undetermined" costs a follow-up question.

So `classify_gap` concludes MISSED_MEASUREMENT — the only outcome that means
the patient — solely on POSITIVE evidence that the equipment was working
through the window: the device was in service, connected, adequately powered,
validly calibrated, and it SYNCED AFTER the reading was due. A device that
reported in after the deadline had its chance and carried nothing; that is the
patient.

Anything less than that is UNDETERMINED. Absent evidence is treated as absent,
never as evidence of adherence and never as evidence against it. A device that
has never reported its battery level is not a device with a healthy battery.

SCOPE

This classifies gaps in DEVICE-SOURCED measurement streams. A manual reading a
patient was asked to take and did not has no equipment to exonerate it, and
must not be routed through here — passing `device=None` returns UNDETERMINED,
which for a manual expectation would be wrong in the other direction.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.models.patient_device import (
    CONNECTIVITY_CONNECTED,
    CONNECTIVITY_DISCONNECTED,
    CONNECTIVITY_UNKNOWN,
    DEVICE_ACTIVE,
    DEVICE_ASSOCIATED,
    DEVICE_BATTERY_LOW,
    DEVICE_CALIBRATION_INVALID,
    DEVICE_CONNECTIVITY_DEGRADED,
    DEVICE_EVENT_ASSOCIATED,
    DEVICE_EVENT_DISASSOCIATED,
    DEVICE_EVENT_RETIRED,
    DEVICE_EVENT_STATUS_CHANGED,
    DEVICE_LOST,
    DEVICE_REPLACED,
    DEVICE_RETIRED,
    DEVICE_STATUSES,
    IMPAIRED_STATUSES,
    DeviceLifecycleEvent,
    PatientDevice,
)

logger = logging.getLogger(__name__)

# The four distinct states v7 requires, plus the honest fifth.
GAP_DEVICE_FAILURE = "device_failure"
GAP_COMMUNICATION_FAILURE = "communication_failure"
GAP_INVALID_MEASUREMENT = "invalid_measurement"
GAP_MISSED_MEASUREMENT = "missed_measurement"
# Not a failure to classify — a refusal to guess. See the module docstring.
GAP_UNDETERMINED = "undetermined"

GAP_STATES = frozenset(
    {
        GAP_DEVICE_FAILURE,
        GAP_COMMUNICATION_FAILURE,
        GAP_INVALID_MEASUREMENT,
        GAP_MISSED_MEASUREMENT,
        GAP_UNDETERMINED,
    }
)

# Exactly one of the five means the patient. Kept as a set of one rather than an
# equality test so the intent survives anyone adding a sixth state.
NON_ADHERENCE_STATES = frozenset({GAP_MISSED_MEASUREMENT})

# How long after a reading was due a sync may still arrive and count as "the
# device had its chance". Devices batch and clocks drift; without a grace
# window a device that syncs four minutes late would look like a comms failure.
DEFAULT_SYNC_GRACE = timedelta(hours=6)

# Below this the device may be unable to take or transmit a reading.
LOW_BATTERY_PERCENT = 15


class DeviceLifecycleError(ValueError):
    """A refused device operation."""


def _aware(value: datetime | None) -> datetime | None:
    """SQLite hands back naive datetimes; comparisons must not explode on that."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def classify_gap(
    *,
    device: PatientDevice | None,
    expected_at: datetime,
    grace: timedelta = DEFAULT_SYNC_GRACE,
) -> dict:
    """Why is there no measurement for `expected_at`?

    Returns the state, whether it counts as non-adherence, and the evidence
    that led there — because a clinician being told a patient missed a reading
    is entitled to see what the device was doing at the time.
    """
    evidence: list[str] = []

    if device is None:
        return _result(
            GAP_UNDETERMINED,
            evidence + ["no device is associated with this measurement stream"],
        )

    expected_at = _aware(expected_at)
    last_sync = _aware(device.last_sync_at)

    # 1. Out of service. The equipment was not there to be used.
    if device.status in {DEVICE_RETIRED, DEVICE_REPLACED, DEVICE_LOST}:
        return _result(
            GAP_DEVICE_FAILURE,
            evidence + [f"device status is {device.status}"],
        )

    # 2. Calibration known bad. A reading would have been meaningless, so its
    #    absence is a device problem and not a behavioural one. Checked before
    #    connectivity because an invalid device that also lost signal is still
    #    fundamentally an invalid-measurement situation.
    if device.calibration_valid is False or device.status == DEVICE_CALIBRATION_INVALID:
        return _result(
            GAP_INVALID_MEASUREMENT,
            evidence + ["device calibration is recorded as invalid"],
        )

    # 3. Power. A flat device cannot take a reading.
    if device.battery_low is True or device.status == DEVICE_BATTERY_LOW:
        return _result(GAP_DEVICE_FAILURE, evidence + ["device reported low battery"])
    if device.battery_percent is not None and device.battery_percent <= LOW_BATTERY_PERCENT:
        return _result(
            GAP_DEVICE_FAILURE,
            evidence + [f"device battery at {device.battery_percent}%"],
        )

    # 4. The link. Disconnected, or degraded, or it simply has not reported
    #    since before the reading was due.
    if (
        device.connectivity_state == CONNECTIVITY_DISCONNECTED
        or device.status == DEVICE_CONNECTIVITY_DEGRADED
    ):
        return _result(
            GAP_COMMUNICATION_FAILURE,
            evidence + [f"connectivity state is {device.connectivity_state}"],
        )

    if last_sync is None:
        return _result(
            GAP_UNDETERMINED,
            evidence + ["device has never synchronised, so nothing is known about the window"],
        )

    if last_sync < expected_at:
        return _result(
            GAP_COMMUNICATION_FAILURE,
            evidence
            + [
                f"last sync {last_sync.isoformat()} predates the expected reading "
                f"{expected_at.isoformat()}"
            ],
        )

    # 5. Everything above is ruled out, but we still need the device to have
    #    been IN SERVICE. A device merely paired or associated has not been put
    #    to work yet.
    if device.status not in {DEVICE_ACTIVE, DEVICE_ASSOCIATED}:
        return _result(
            GAP_UNDETERMINED,
            evidence + [f"device status {device.status} is not an in-service state"],
        )

    if device.connectivity_state != CONNECTIVITY_CONNECTED:
        # Reaches here only when state is UNKNOWN — we have a post-deadline sync
        # but no positive connectivity. Not enough to name the patient.
        return _result(
            GAP_UNDETERMINED,
            evidence + ["connectivity state is unknown despite a recent sync"],
        )

    if last_sync > expected_at + grace:
        # It did report, but so late that the reading may simply not have been
        # possible in the window.
        return _result(
            GAP_COMMUNICATION_FAILURE,
            evidence + [f"sync arrived more than {grace} after the reading was due"],
        )

    # Positive evidence: in service, connected, powered, validly calibrated, and
    # it reported after the reading was due carrying nothing. This is the only
    # path to naming the patient.
    return _result(
        GAP_MISSED_MEASUREMENT,
        evidence
        + [
            "device was in service and connected",
            f"device synchronised at {last_sync.isoformat()}, after the reading was due, "
            "and carried no measurement",
        ],
    )


def _result(state: str, evidence: list[str]) -> dict:
    return {
        "state": state,
        # Surfaced explicitly so no caller has to remember which of the five
        # states means the patient.
        "counts_as_non_adherence": state in NON_ADHERENCE_STATES,
        "attributable_to_device": state
        in {GAP_DEVICE_FAILURE, GAP_COMMUNICATION_FAILURE, GAP_INVALID_MEASUREMENT},
        "evidence": evidence,
    }


# --------------------------------------------------------------------------
# Lifecycle transitions
# --------------------------------------------------------------------------


def record_event(
    db: Session,
    *,
    device: PatientDevice,
    event: str,
    from_status: str | None = None,
    to_status: str | None = None,
    actor_user_id: int | None = None,
    reason: str | None = None,
) -> DeviceLifecycleEvent:
    row = DeviceLifecycleEvent(
        device_id=device.id,
        patient_id=device.patient_id,
        event=event,
        from_status=from_status,
        to_status=to_status,
        actor_user_id=actor_user_id,
        reason=reason,
    )
    db.add(row)
    db.flush()
    return row


def set_status(
    db: Session,
    *,
    device: PatientDevice,
    status: str,
    actor_user_id: int | None = None,
    reason: str | None = None,
) -> PatientDevice:
    """Move a device to a new lifecycle state, recording where it came from."""
    if status not in DEVICE_STATUSES:
        raise DeviceLifecycleError(
            f"unknown device status {status!r}; allowed: {', '.join(sorted(DEVICE_STATUSES))}"
        )
    previous = device.status
    device.status = status
    db.flush()
    record_event(
        db,
        device=device,
        event=DEVICE_EVENT_STATUS_CHANGED,
        from_status=previous,
        to_status=status,
        actor_user_id=actor_user_id,
        reason=reason,
    )
    return device


def associate(
    db: Session, *, device: PatientDevice, patient_id: int, actor_user_id: int | None = None
) -> PatientDevice:
    """Issue a device to a patient.

    Refused while the device still belongs to somebody else. Silently moving a
    device between patients would attach one person's readings to another's
    record, which is the worst thing this module could do.
    """
    if device.patient_id is not None and device.patient_id != patient_id:
        raise DeviceLifecycleError(
            "this device is still associated with another patient; "
            "disassociate it first so its readings stay attributable"
        )
    if device.status in {DEVICE_RETIRED, DEVICE_LOST}:
        raise DeviceLifecycleError(f"a {device.status} device cannot be issued to a patient")

    device.patient_id = patient_id
    device.associated_at = datetime.now(timezone.utc)
    if device.status not in IMPAIRED_STATUSES:
        device.status = DEVICE_ASSOCIATED
    db.flush()
    record_event(
        db,
        device=device,
        event=DEVICE_EVENT_ASSOCIATED,
        to_status=device.status,
        actor_user_id=actor_user_id,
    )
    return device


def disassociate(
    db: Session,
    *,
    device: PatientDevice,
    actor_user_id: int | None = None,
    reason: str | None = None,
) -> PatientDevice:
    """Take a device back, keeping the history of who held it."""
    event = record_event(
        db,
        device=device,
        event=DEVICE_EVENT_DISASSOCIATED,
        from_status=device.status,
        actor_user_id=actor_user_id,
        reason=reason,
    )
    # The event keeps the patient; the device does not. That ordering is what
    # preserves attributability of past readings.
    event.patient_id = device.patient_id
    device.patient_id = None
    device.associated_at = None
    db.flush()
    return device


def retire(
    db: Session,
    *,
    device: PatientDevice,
    reason: str,
    replaced_by: PatientDevice | None = None,
    actor_user_id: int | None = None,
) -> PatientDevice:
    if not reason or not reason.strip():
        raise DeviceLifecycleError("retiring a device must say why")
    device.status = DEVICE_REPLACED if replaced_by is not None else DEVICE_RETIRED
    device.retired_at = datetime.now(timezone.utc)
    device.retirement_reason = reason.strip()
    device.replaced_by_device_id = replaced_by.id if replaced_by is not None else None
    db.flush()
    record_event(
        db,
        device=device,
        event=DEVICE_EVENT_RETIRED,
        to_status=device.status,
        actor_user_id=actor_user_id,
        reason=reason.strip(),
    )
    return device


def record_sync(
    db: Session,
    *,
    device: PatientDevice,
    at: datetime | None = None,
    battery_percent: int | None = None,
    connectivity: str = CONNECTIVITY_CONNECTED,
) -> PatientDevice:
    """A device reported in. Update what we know about it."""
    if connectivity not in {
        CONNECTIVITY_CONNECTED,
        CONNECTIVITY_DISCONNECTED,
        CONNECTIVITY_UNKNOWN,
    }:
        raise DeviceLifecycleError(f"unknown connectivity state {connectivity!r}")
    now = at or datetime.now(timezone.utc)
    device.last_sync_at = now
    device.last_seen_at = now
    device.connectivity_state = connectivity
    if battery_percent is not None:
        device.battery_percent = battery_percent
        device.battery_low = battery_percent <= LOW_BATTERY_PERCENT
    db.flush()
    return device


def association_at(db: Session, *, device_id: int, when: datetime) -> int | None:
    """Which patient held this device at a given moment.

    A reading from March belongs to whoever had the device in March, not to
    whoever has it now. Without this, reissuing a device moves old readings
    onto a new person's record.
    """
    when = _aware(when)
    events = (
        db.query(DeviceLifecycleEvent)
        .filter(
            DeviceLifecycleEvent.device_id == device_id,
            DeviceLifecycleEvent.event.in_([DEVICE_EVENT_ASSOCIATED, DEVICE_EVENT_DISASSOCIATED]),
        )
        # id breaks ties: two events recorded in the same second would
        # otherwise be ordered arbitrarily, and "who held this device" would
        # depend on which row the database happened to return first.
        .order_by(DeviceLifecycleEvent.occurred_at.asc(), DeviceLifecycleEvent.id.asc())
        .all()
    )
    held_by: int | None = None
    for e in events:
        occurred = _aware(e.occurred_at)
        if occurred is None or occurred > when:
            break
        held_by = e.patient_id if e.event == DEVICE_EVENT_ASSOCIATED else None
    return held_by
