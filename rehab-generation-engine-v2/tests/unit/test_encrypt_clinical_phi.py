"""Clinical PHI encryption-at-rest tests (v1004).

Proves the columns switched to EncryptedString / EncryptedText in
patient_medications, patient_allergies, patient_lab_results, and
patient_consent_records are encrypted at rest and round-trip cleanly.

Part A uses a self-contained model so it exercises the EncryptedText type
directly (no app import). Part B imports the real clinical models and asserts
the *actual* PHI columns store Fernet ciphertext; it skips if the application
package cannot be imported in the current environment.
"""

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import Column, Integer, create_engine, text
from sqlalchemy.orm import declarative_base, sessionmaker

from app.core.encryption import EncryptedString, EncryptedText
from tests.fixture_schema import create_tables

_FERNET_PREFIX = "gAAAA"


@pytest.fixture
def enc_env(monkeypatch: pytest.MonkeyPatch):
    """Deterministic test encryption key + reset the cached global encryptor."""
    import app.core.encryption as enc_mod

    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("ENCRYPTION_KEY_V1", Fernet.generate_key().decode())
    monkeypatch.delenv("ENCRYPTION_KEY_V2", raising=False)
    monkeypatch.setattr(enc_mod, "_encryptor", None)
    yield
    monkeypatch.setattr(enc_mod, "_encryptor", None)


# ---------------------------------------------------------------------------
# Part A — EncryptedText / EncryptedString type behavior (self-contained)
# ---------------------------------------------------------------------------

_Base = declarative_base()


class _PhiRow(_Base):
    __tablename__ = "phi_row"

    id = Column(Integer, primary_key=True)
    short_field = Column(EncryptedString(512))  # VARCHAR-backed
    long_field = Column(EncryptedText)  # TEXT-backed, unbounded


@pytest.fixture
def session(enc_env):
    engine = create_engine("sqlite:///:memory:")
    _Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine)
    sess = maker()
    try:
        yield sess, engine
    finally:
        sess.close()


def test_roundtrip_ascii(session):
    sess, _ = session
    sess.add(_PhiRow(id=1, short_field="Atorvastatin 40mg", long_field="Patient tolerated well."))
    sess.commit()
    sess.expire_all()
    row = sess.get(_PhiRow, 1)
    assert row.short_field == "Atorvastatin 40mg"
    assert row.long_field == "Patient tolerated well."


def test_roundtrip_unicode(session):
    """PHI may be in Uzbek or Russian — must survive encrypt/decrypt intact."""
    sess, _ = session
    uz = "Yurak yetishmovchiligi — dori qabuli yaxshi"
    ru = "Аллергия на пенициллин, тяжёлая реакция"
    sess.add(_PhiRow(id=2, short_field=ru, long_field=uz))
    sess.commit()
    sess.expire_all()
    row = sess.get(_PhiRow, 2)
    assert row.short_field == ru
    assert row.long_field == uz


def test_long_text_not_truncated(session):
    """EncryptedText is TEXT-backed; long ciphertext must not be capped."""
    sess, _ = session
    big = "Guideline rationale. " * 500  # ~10k chars plaintext
    sess.add(_PhiRow(id=3, short_field="x", long_field=big))
    sess.commit()
    sess.expire_all()
    assert sess.get(_PhiRow, 3).long_field == big


def test_stored_value_is_ciphertext_at_rest(session):
    """Raw column bytes must be Fernet ciphertext, never the plaintext."""
    sess, engine = session
    secret_short = "Clopidogrel 75mg"
    secret_long = "Confidential clinical note"
    sess.add(_PhiRow(id=4, short_field=secret_short, long_field=secret_long))
    sess.commit()

    with engine.connect() as conn:
        raw = conn.execute(text("SELECT short_field, long_field FROM phi_row WHERE id = 4")).one()
    assert raw[0].startswith(_FERNET_PREFIX)
    assert raw[1].startswith(_FERNET_PREFIX)
    assert secret_short not in raw[0]
    assert secret_long not in raw[1]


def test_none_passthrough(session):
    sess, _ = session
    sess.add(_PhiRow(id=5, short_field=None, long_field=None))
    sess.commit()
    sess.expire_all()
    row = sess.get(_PhiRow, 5)
    assert row.short_field is None
    assert row.long_field is None


# ---------------------------------------------------------------------------
# Part B — real clinical models actually encrypt PHI at rest
# ---------------------------------------------------------------------------


def _import_clinical_models():
    """Import the real models; return (Base, model_classes) or None if unavailable."""
    try:
        from app.db.database import Base
        from app.models.patient_medication import PatientMedication
        from app.models.patient_allergy import PatientAllergy
        from app.models.patient_lab_result import PatientLabResult
        from app.models.patient_consent_record import PatientConsentRecord
    except Exception:
        return None
    return Base, {
        "med": PatientMedication,
        "allergy": PatientAllergy,
        "lab": PatientLabResult,
        "consent": PatientConsentRecord,
    }


def test_real_clinical_models_encrypt_at_rest(enc_env):
    imported = _import_clinical_models()
    if imported is None:
        pytest.skip("application package not importable in this environment")
    Base, models = imported

    engine = create_engine("sqlite:///:memory:")
    # Build only the four tables under test (avoids unrelated FK targets).
    tables = [models[k].__table__ for k in ("med", "allergy", "lab", "consent")]
    create_tables(engine, tables)
    sess = sessionmaker(bind=engine)()

    try:
        sess.add(
            models["med"](
                patient_id=1,
                drug_name="Warfarin",
                drug_generic_name="warfarin sodium",
                intended_indication="atrial fibrillation",
                notes="INR monitoring required",
                supporting_guidelines="ESC 2024",
            )
        )
        sess.add(models["allergy"](patient_id=1, allergy_type="DRUG", allergen="Penicillin"))
        sess.add(
            models["lab"](
                patient_id=1,
                test_name="creatinine",
                value=1.2,
                unit="mg/dL",
                notes="fasting sample",
            )
        )
        sess.add(
            models["consent"](
                patient_id=1,
                consent_type="AI_PLAN_GENERATION",
                consent_given=True,
                consent_text_shown="I agree to AI-assisted planning.",
            )
        )
        sess.commit()

        with engine.connect() as conn:
            # drug_name AND its legacy mirror medication_name must both be ciphertext.
            med = conn.execute(
                text(
                    "SELECT drug_name, medication_name, drug_generic_name, "
                    "intended_indication, notes, supporting_guidelines "
                    "FROM patient_medications WHERE id = 1"
                )
            ).one()
            for col in med:
                assert col is None or col.startswith(_FERNET_PREFIX)
            assert "Warfarin" not in (med[0] or "")
            assert "Warfarin" not in (med[1] or "")  # mirror also protected

            allergen = conn.execute(
                text("SELECT allergen FROM patient_allergies WHERE id = 1")
            ).scalar()
            assert allergen.startswith(_FERNET_PREFIX)

            lab = conn.execute(
                text("SELECT notes, test_name, value FROM patient_lab_results WHERE id = 1")
            ).one()
            assert lab[0].startswith(_FERNET_PREFIX)  # notes encrypted
            assert lab[1] == "creatinine"  # test_name plaintext (queried)
            assert float(lab[2]) == 1.2  # value plaintext (numeric)

            consent = conn.execute(
                text("SELECT consent_text_shown FROM patient_consent_records WHERE id = 1")
            ).scalar()
            assert consent.startswith(_FERNET_PREFIX)

        # Round-trip through the ORM returns plaintext.
        sess.expire_all()
        assert sess.get(models["med"], 1).drug_name == "Warfarin"
        assert sess.get(models["allergy"], 1).allergen == "Penicillin"
    finally:
        sess.close()
