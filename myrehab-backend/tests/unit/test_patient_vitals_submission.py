from types import SimpleNamespace

from app.api.endpoints import patient_vitals


class _DB:
    def __init__(self):
        self.committed = False

    def add(self, _value):
        return None

    def commit(self):
        self.committed = True

    def refresh(self, value):
        value.id = 1

    def query(self, *_args, **_kwargs):
        raise RuntimeError("not needed for this contract")


def test_a_blood_glucose_reading_alone_is_stored(monkeypatch):
    """A glucose-only reading must not be rejected as an empty vital record."""
    monkeypatch.setattr(patient_vitals, "_check_patient_access", lambda *_args: None)
    user = SimpleNamespace(id=22, role="doctor")
    db = _DB()

    response = patient_vitals.create_vital_sign(
        patient_id=7,
        data=patient_vitals.VitalSignCreate(blood_glucose=126),
        current_user=user,
        db=db,
        clinic_id=3,
    )

    assert response["blood_glucose"] == 126.0
    assert db.committed is True
