"""Regression: free-text clinical notes were stored as plaintext `Text` at rest.

Subagent/DB audit found DOB + narrative clinical notes unencrypted while the
structured identifiers (name, phone, diagnosis) were Fernet-encrypted. These
note columns carry clinical PHI (pain narrative, red-flag notes, MDT discussion,
adverse-event review). They must be encrypted at rest.

DB column type is unchanged (EncryptedText maps to TEXT), so this is an
application-layer change with no schema migration; all target columns were empty
in production at fix time, so there is no legacy plaintext to migrate.

A behavioural roundtrip test also runs: a written note must NOT be readable as
plaintext in the underlying storage.
"""

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.core.encryption import EncryptedText, EncryptedString
from app.db.database import Base
from app.models.daily_log import DailyLog
from app.models.dpi_assessment import DpiAssessment
from app.models.daily_task import DailyTask
from app.models.mdt import MdtMeeting
from app.models.baseline_assessment import BaselineAssessment
from app.models.adverse_event import AdverseEvent

ENC = (EncryptedText, EncryptedString)

NOTE_COLUMNS = [
    (DailyLog, "pain_notes"),
    (DailyLog, "notes"),
    (DpiAssessment, "clinical_notes"),
    (DailyTask, "patient_notes"),
    (MdtMeeting, "discussion_notes"),
    (MdtMeeting, "follow_up_notes"),
    (BaselineAssessment, "red_flags_notes"),
    (AdverseEvent, "review_notes"),
]


@pytest.mark.parametrize("model,col", NOTE_COLUMNS)
def test_note_column_is_encrypted_type(model, col):
    coltype = model.__table__.c[col].type
    assert isinstance(coltype, ENC), f"{model.__name__}.{col} is {coltype!r}, expected encrypted"


def test_written_note_is_ciphertext_at_rest(monkeypatch):
    import app.core.encryption as enc

    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("ENCRYPTION_KEY_V1", Fernet.generate_key().decode())
    monkeypatch.setattr(enc, "_encryptor", None)

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[DailyLog.__table__])
    with engine.begin() as c:  # RC-033: a daily log belongs to a real patient of a clinic
        c.execute(text("CREATE TABLE IF NOT EXISTS patients (id INTEGER PRIMARY KEY, clinic_id INTEGER)"))
        c.execute(text("INSERT INTO patients (id, clinic_id) VALUES (1, 1)"))
    s = sessionmaker(bind=engine)()
    secret = "Patient reports sharp chest pain during exercise"
    s.add(DailyLog(patient_id=1, pain_notes=secret))
    s.commit()

    # Raw stored value must not be the plaintext.
    raw = engine.connect().execute(text("SELECT pain_notes FROM daily_logs")).scalar()
    assert raw is not None and raw != secret and secret not in raw
    # ORM read decrypts back to the original.
    s.expire_all()
    assert s.query(DailyLog).first().pain_notes == secret
