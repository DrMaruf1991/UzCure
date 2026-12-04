"""A reading outside the range a doctor set notifies the doctors (owner decision D6, 2026-10-24).

Only doctor-set ranges are judged (no built-in cut-offs). One warning notice per
active assigned doctor, at most one per vital per patient per clinic day; no escalation.
"""
from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.core.clinic_time import clinic_today
from app.services.notification_delivery_scope import recipient_delivery_scope
from app.services.vital_ranges import VITALS, current_ranges, number_text, outside

logger = logging.getLogger(__name__)

EVENT = "vital_out_of_range"


def alert_out_of_range(db: Session, vital, clinic_id: int) -> int:
    """Route a notice per out-of-range vital to every actively assigned doctor; returns the count."""
    from app.models.doctor_patient import DoctorPatient, active_assignment_filter
    from app.models.patient import Patient
    from app.services.notification_router import NotificationEvent, UnifiedNotificationRouter

    # doctor_patient has no RLS; the clinical entries do (patient or assigned doctor only), so
    # the ranges are read as an assigned doctor, not as the nurse or staff member on the request.
    doctors = [
        rel.doctor_id
        for rel in db.query(DoctorPatient).filter(
            active_assignment_filter(patient_id=vital.patient_id, clinic_id=clinic_id)
        )
    ]
    if not doctors:
        return 0
    with recipient_delivery_scope(db, doctors[0]):
        ranges = current_ranges(db, vital.patient_id, clinic_id)
    if not ranges:
        return 0
    found = outside({v: getattr(vital, v, None) for v in VITALS}, ranges)
    if not found:
        return 0

    patient = db.query(Patient).filter(Patient.id == vital.patient_id).first()
    name = getattr(patient, "first_name", "") or f"#{vital.patient_id}"
    day = clinic_today().isoformat()
    router, routed = UnifiedNotificationRouter(db), 0
    for code, value, range_text in found:
        for doctor_id in doctors:
            router.route_sync(
                NotificationEvent(
                    EVENT,
                    patient_id=vital.patient_id,
                    doctor_user_id=doctor_id,
                    template_key=EVENT,
                    template_params={"patient_id": vital.patient_id, "patient_name": name,
                                     "vital": code, "value": number_text(value), "range": range_text},
                    severity="high",
                    reference_type="vital_sign",
                    reference_id=vital.id,
                    dedup_ref_key=f"vital_range:{vital.patient_id}:{code}:{day}",
                ),
                own_transaction=False,
            )
            routed += 1
    db.commit()
    return routed


def evaluate_reading(db: Session, vital, clinic_id: int | None) -> int:
    """`alert_out_of_range` that can never fail the reading save: log, roll back the notices, go on."""
    try:
        if clinic_id is None:
            from app.models.patient import Patient

            row = db.query(Patient.clinic_id).filter(Patient.id == vital.patient_id).first()
            clinic_id = row[0] if row else None
        return alert_out_of_range(db, vital, clinic_id) if clinic_id is not None else 0
    except Exception:
        logger.exception("[Vitals] range evaluation failed for reading %s; the reading is stored", getattr(vital, "id", None))
        try:
            db.rollback()
        except Exception:
            logger.exception("[Vitals] rollback after failed range evaluation failed")
        return 0
