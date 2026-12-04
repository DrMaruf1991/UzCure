"""Remote device endpoints — v7 section 26D.

    POST /api/devices                          register a device
    POST /api/devices/{id}/associate           issue it to a patient
    POST /api/devices/{id}/disassociate        take it back
    POST /api/devices/{id}/status              move it through the lifecycle
    POST /api/devices/{id}/sync                the device reported in
    POST /api/devices/{id}/retire              retire or replace it
    GET  /api/devices/patient/{patient_id}     what this patient has
    POST /api/devices/{id}/explain-gap         why is a reading missing?

`explain-gap` is the endpoint the rest of this exists to serve. Everything
above it is bookkeeping whose only purpose is to make that question answerable
without blaming the patient for a flat battery.

The response never says "non-adherent" as a bare verdict: it returns the state,
the explicit `counts_as_non_adherence` flag, and the evidence behind it, so a
clinician about to have a compliance conversation can see what the equipment
was doing at the time.
"""

from __future__ import annotations

import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.api.deps.patient_access import assert_patient_access
from app.api.deps.tenant import get_current_clinic_id
from app.db.database import get_db
from app.models.patient_device import DEVICE_REGISTERED, PatientDevice
from app.services import device_lifecycle as service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/devices", tags=["Remote Devices"])

# Devices are issued and serviced by clinical staff, not by patients.
_STAFF = ["doctor", "nurse", "clinic_admin", "admin"]


class DeviceIn(BaseModel):
    device_type: str
    manufacturer: str | None = None
    model: str | None = None
    serial_number: str | None = None
    platform_identifier: str | None = None
    firmware_version: str | None = None


class AssociateIn(BaseModel):
    patient_id: int


class StatusIn(BaseModel):
    status: str
    reason: str | None = None


class SyncIn(BaseModel):
    battery_percent: int | None = None
    connectivity: str = "connected"
    at: datetime | None = None


class RetireIn(BaseModel):
    reason: str
    replaced_by_device_id: int | None = None


class GapIn(BaseModel):
    expected_at: datetime


def _get(db: Session, device_id: int, clinic_id: int) -> PatientDevice:
    row = (
        db.query(PatientDevice)
        .filter(PatientDevice.id == device_id, PatientDevice.clinic_id == clinic_id)
        .first()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="device not found")
    return row


@router.post("", status_code=201)
def register_device(
    body: DeviceIn,
    db: Session = Depends(get_db),
    user=Depends(require_roles(_STAFF)),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """Add a device to the clinic's inventory. Not yet anybody's."""
    device = PatientDevice(clinic_id=clinic_id, status=DEVICE_REGISTERED, **body.model_dump())
    db.add(device)
    db.flush()
    service.record_event(
        db,
        device=device,
        event="registered",
        to_status=DEVICE_REGISTERED,
        actor_user_id=user.id,
    )
    db.commit()
    return {"id": device.id, "status": device.status}


@router.post("/{device_id}/associate")
def associate_device(
    device_id: int,
    body: AssociateIn,
    db: Session = Depends(get_db),
    user=Depends(require_roles(_STAFF)),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """Issue a device to a patient you look after."""
    device = _get(db, device_id, clinic_id)
    assert_patient_access(db, user, body.patient_id, clinic_id)
    try:
        service.associate(db, device=device, patient_id=body.patient_id, actor_user_id=user.id)
    except service.DeviceLifecycleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    return {"id": device.id, "patient_id": device.patient_id, "status": device.status}


@router.post("/{device_id}/disassociate")
def disassociate_device(
    device_id: int,
    body: StatusIn | None = None,
    db: Session = Depends(get_db),
    user=Depends(require_roles(_STAFF)),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """Take a device back. The history of who held it is kept."""
    device = _get(db, device_id, clinic_id)
    if device.patient_id is not None:
        assert_patient_access(db, user, device.patient_id, clinic_id)
    service.disassociate(
        db, device=device, actor_user_id=user.id, reason=(body.reason if body else None)
    )
    db.commit()
    return {"id": device.id, "patient_id": device.patient_id}


@router.post("/{device_id}/status")
def set_device_status(
    device_id: int,
    body: StatusIn,
    db: Session = Depends(get_db),
    user=Depends(require_roles(_STAFF)),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    device = _get(db, device_id, clinic_id)
    try:
        service.set_status(
            db, device=device, status=body.status, actor_user_id=user.id, reason=body.reason
        )
    except service.DeviceLifecycleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    return {"id": device.id, "status": device.status}


@router.post("/{device_id}/sync")
def record_device_sync(
    device_id: int,
    body: SyncIn,
    db: Session = Depends(get_db),
    _user=Depends(require_roles(_STAFF)),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """The device reported in. This is what makes a later gap explainable."""
    device = _get(db, device_id, clinic_id)
    try:
        service.record_sync(
            db,
            device=device,
            at=body.at,
            battery_percent=body.battery_percent,
            connectivity=body.connectivity,
        )
    except service.DeviceLifecycleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    return {
        "id": device.id,
        "last_sync_at": device.last_sync_at.isoformat() if device.last_sync_at else None,
        "battery_low": device.battery_low,
        "connectivity_state": device.connectivity_state,
    }


@router.post("/{device_id}/retire")
def retire_device(
    device_id: int,
    body: RetireIn,
    db: Session = Depends(get_db),
    user=Depends(require_roles(_STAFF)),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    device = _get(db, device_id, clinic_id)
    successor = (
        _get(db, body.replaced_by_device_id, clinic_id)
        if body.replaced_by_device_id is not None
        else None
    )
    try:
        service.retire(
            db,
            device=device,
            reason=body.reason,
            replaced_by=successor,
            actor_user_id=user.id,
        )
    except service.DeviceLifecycleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    return {"id": device.id, "status": device.status, "replaced_by": device.replaced_by_device_id}


@router.get("/patient/{patient_id}")
def list_patient_devices(
    patient_id: int,
    db: Session = Depends(get_db),
    user=Depends(require_roles(_STAFF)),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """Every device currently issued to a patient, with its state."""
    assert_patient_access(db, user, patient_id, clinic_id)
    rows = (
        db.query(PatientDevice)
        .filter(PatientDevice.patient_id == patient_id, PatientDevice.clinic_id == clinic_id)
        .order_by(PatientDevice.id.asc())
        .all()
    )
    return {
        "patient_id": patient_id,
        "total": len(rows),
        "devices": [
            {
                "id": d.id,
                "device_type": d.device_type,
                "manufacturer": d.manufacturer,
                "model": d.model,
                "status": d.status,
                "connectivity_state": d.connectivity_state,
                "last_sync_at": d.last_sync_at.isoformat() if d.last_sync_at else None,
                "battery_percent": d.battery_percent,
                "battery_low": d.battery_low,
                "calibration_valid": d.calibration_valid,
                "calibration_due_at": (
                    d.calibration_due_at.isoformat() if d.calibration_due_at else None
                ),
                "firmware_version": d.firmware_version,
            }
            for d in rows
        ],
    }


@router.post("/{device_id}/explain-gap")
def explain_gap(
    device_id: int,
    body: GapIn,
    db: Session = Depends(get_db),
    user=Depends(require_roles(_STAFF)),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """Why is there no measurement for this moment?

    Returns one of the four distinct states v7 requires, plus `undetermined`
    when the evidence does not support any of them. `counts_as_non_adherence`
    is true for exactly one state, and the evidence list says how it got there.
    """
    device = _get(db, device_id, clinic_id)
    if device.patient_id is not None:
        assert_patient_access(db, user, device.patient_id, clinic_id)
    result = service.classify_gap(device=device, expected_at=body.expected_at)
    if result["counts_as_non_adherence"]:
        logger.info(
            "device_gap_attributed_to_patient device_id=%s patient_id=%s expected_at=%s",
            device.id,
            device.patient_id,
            body.expected_at.isoformat(),
        )
    return {"device_id": device.id, "expected_at": body.expected_at.isoformat(), **result}
