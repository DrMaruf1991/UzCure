"""Regression: patient.date_of_birth (a HIPAA identifier) was plaintext at rest.

It was `Column(DateTime)`. The audit found DOB unencrypted while other patient
identifiers were Fernet-encrypted. Encrypting it needs a type that still returns
a real date object so the age-math call sites keep working:
  - _compute_age(dob): dob.year/.month/.day
  - dpi.py: date.today() - patient.date_of_birth  (requires date - date)
  - patient_education_generator: dob.year/.month/.day

EncryptedDate stores Fernet ciphertext (VARCHAR) and returns a datetime.date.
DOB was empty in production at fix time, so the column-type migration is clean.
"""

import datetime

from cryptography.fernet import Fernet
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.core.encryption import EncryptedDate
from app.db.database import Base
from app.models.patient import Patient
from app.features.plan_generation.infrastructure.patient_repo import _compute_age


def test_dob_column_is_encrypted_type():
    coltype = Patient.__table__.c["date_of_birth"].type
    assert isinstance(coltype, EncryptedDate), f"date_of_birth is {coltype!r}"


def test_dob_ciphertext_at_rest_and_roundtrips_to_date(monkeypatch):
    import app.core.encryption as enc

    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("ENCRYPTION_KEY_V1", Fernet.generate_key().decode())
    monkeypatch.setattr(enc, "_encryptor", None)

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[Patient.__table__])
    s = sessionmaker(bind=engine)()
    dob = datetime.date(1980, 6, 15)
    s.add(Patient(id=1, user_id=1, clinic_id=1, date_of_birth=dob))
    s.commit()

    raw = engine.connect().execute(text("SELECT date_of_birth FROM patients")).scalar()
    assert raw and "1980-06-15" not in raw  # ciphertext, not the plaintext date

    s.expire_all()
    # Read the column directly (avoids eager-loading Patient relationships that
    # aren't part of this mini-schema); the type decorator still decrypts it.
    got = s.query(Patient.date_of_birth).filter(Patient.id == 1).scalar()
    assert isinstance(got, datetime.date)
    assert got == dob
    # Age math still works (the real reason we return a date, not a string).
    assert _compute_age(got) == datetime.date.today().year - 1980 - (
        (datetime.date.today().month, datetime.date.today().day) < (6, 15)
    )


def test_dob_accepts_datetime_input_and_normalizes(monkeypatch):
    import app.core.encryption as enc

    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("ENCRYPTION_KEY_V1", Fernet.generate_key().decode())
    monkeypatch.setattr(enc, "_encryptor", None)

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[Patient.__table__])
    s = sessionmaker(bind=engine)()
    s.add(Patient(id=2, user_id=2, clinic_id=1, date_of_birth=datetime.datetime(1990, 1, 2, 13, 45)))
    s.commit()
    s.expire_all()
    got = s.query(Patient.date_of_birth).filter(Patient.id == 2).scalar()
    assert isinstance(got, datetime.date)
    assert got == datetime.date(1990, 1, 2)
