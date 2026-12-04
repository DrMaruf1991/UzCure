from decimal import Decimal

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models.clinic import Clinic
from app.models.patient import Patient
from app.models.rehab_progress import RehabProgress
from tests.fixture_schema import create_tables


def test_dose_modifier_is_decimal():
    engine = create_engine("sqlite:///:memory:")
    SessionLocal = sessionmaker(bind=engine)
    create_tables(engine, Clinic)
    create_tables(engine, Patient)
    create_tables(engine, RehabProgress)

    db = SessionLocal()
    try:
        clinic = Clinic(name="Test Clinic", slug="test-clinic")
        db.add(clinic)
        db.flush()

        patient = Patient(clinic_id=clinic.id)
        db.add(patient)
        db.flush()

        progress = RehabProgress(patient_id=patient.id, dose_modifier=Decimal("0.500"))
        db.add(progress)
        db.commit()
        db.refresh(progress)

        assert isinstance(progress.dose_modifier, Decimal)
        assert progress.dose_modifier == Decimal("0.500")
    finally:
        db.close()
