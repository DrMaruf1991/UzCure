"""
Patient Vital Signs — v6.2
Tracks vital signs for safety decisions (exercise load, monitoring thresholds).
Evidence: AHA/ACC Guidelines, ESC Cardiac Rehab 2020, ACSM Exercise Testing 11th Ed.
"""

from sqlalchemy import Column, Integer, String, DateTime, Numeric, Boolean, ForeignKey, Text
from sqlalchemy.sql import func
from app.db.database import Base


class PatientVitalSign(Base):
    __tablename__ = "patient_vital_signs"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    recorded_by = Column(
        Integer, ForeignKey("users.id"), nullable=True
    )  # doctor/nurse who recorded

    # Core vitals
    systolic_bp = Column(Integer, nullable=True)  # mmHg
    diastolic_bp = Column(Integer, nullable=True)  # mmHg
    heart_rate = Column(Integer, nullable=True)  # bpm
    respiratory_rate = Column(Integer, nullable=True)  # breaths/min
    temperature = Column(Numeric(4, 1), nullable=True)  # Celsius
    spo2 = Column(Integer, nullable=True)  # %
    # mg/dL — patient-self-recordable; monitored ONLY when the plan lists a
    # blood_glucose parameter (i.e. the patient's conditions warrant it).
    blood_glucose = Column(Numeric(5, 1), nullable=True)
    weight_kg = Column(Numeric(5, 1), nullable=True)
    height_cm = Column(Numeric(5, 1), nullable=True)

    # Derived
    bmi = Column(Numeric(4, 1), nullable=True)
    map_mmhg = Column(Integer, nullable=True)  # Mean Arterial Pressure

    # Context
    position = Column(String(20), nullable=True)  # supine, sitting, standing
    is_resting = Column(Boolean, default=True)
    notes = Column(Text, nullable=True)

    # -- Provenance and quality (v7 26D) -------------------------------------
    # WHICH device produced this reading. Nullable because a clinician taking a
    # blood pressure by hand has no device, and NULL says exactly that instead
    # of pointing at an invented one.
    #
    # This matters beyond bookkeeping: a device reissued to another patient
    # would otherwise leave its old readings looking like they came from
    # whoever holds it now. See device_lifecycle.association_at.
    device_id = Column(
        Integer, ForeignKey("patient_devices.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # The device's own assessment of the reading -- e.g. a cuff reporting
    # movement artefact. An unflagged reading is not thereby a good one; NULL
    # means the device said nothing.
    measurement_quality = Column(String(20), nullable=True)

    recorded_at = Column(DateTime(timezone=True), server_default=func.now())
    created_at = Column(DateTime(timezone=True), server_default=func.now())
