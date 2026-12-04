from datetime import date
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.endpoints.doctor_patient import ImportReferralRequest, import_referral_patient
from app.db.database import Base
from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.patient import Patient
from app.models.patient_referral import PatientReferral
from app.models.user import User
from tests.conftest_sqlite_helper import create_all_sqlite_safe, drop_all_sqlite_safe

engine = create_engine(
    'sqlite://',
    connect_args={'check_same_thread': False},
    poolclass=StaticPool,
)
Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def test_import_referral_persists_every_supported_field(monkeypatch):
    create_all_sqlite_safe(engine, Base)
    db = Session()
    clinic = Clinic(id=41, name='Referral Test Clinic', slug='referral-test', is_active=True)
    doctor_user = User(id=410, role='doctor', is_active=True, hashed_password='x')
    db.add_all(
        [
            clinic,
            doctor_user,
            Doctor(user_id=doctor_user.id, is_verified=True),
            DoctorClinicMembership(
                doctor_user_id=doctor_user.id,
                clinic_id=clinic.id,
                status='active',
                is_primary_membership=True,
            ),
        ]
    )
    db.commit()

    monkeypatch.setattr(
        'app.api.endpoints.doctor_patient._notify_patient_doctor_assigned',
        lambda *args, **kwargs: None,
    )

    result = import_referral_patient(
        payload=ImportReferralRequest(
            full_name='Referral Patient',
            diagnosis='M17.11',
            referring_institution='City Hospital',
            referring_doctor='Dr Sender',
            referring_department='Orthopaedics',
            referral_date=date(2026, 7, 20),
            date_of_birth=date(1985, 3, 2),
            external_patient_id='EXT-4481',
            reason_for_referral='Post-operative rehabilitation',
            current_medications='Medication A',
            allergies='Latex',
            urgency='urgent',
        ),
        current_user=SimpleNamespace(id=doctor_user.id, role='doctor'),
        db=db,
        clinic_id=clinic.id,
    )

    db.expire_all()
    patient = db.query(Patient).filter(Patient.id == result['patient_id']).one()
    referral = db.query(PatientReferral).filter(PatientReferral.id == result['referral_id']).one()

    assert patient.date_of_birth == date(1985, 3, 2)
    assert patient.external_patient_code == 'EXT-4481'
    assert referral.clinic_id == clinic.id
    assert referral.patient_id == patient.id
    assert referral.imported_by_doctor_id == doctor_user.id
    assert referral.referring_institution == 'City Hospital'
    assert referral.referring_doctor == 'Dr Sender'
    assert referral.referring_department == 'Orthopaedics'
    assert referral.referral_date == date(2026, 7, 20)
    assert referral.reason_for_referral == 'Post-operative rehabilitation'
    assert referral.current_medications == 'Medication A'
    assert referral.allergies == 'Latex'
    assert referral.urgency == 'urgent'

    db.close()
    drop_all_sqlite_safe(engine, Base)
