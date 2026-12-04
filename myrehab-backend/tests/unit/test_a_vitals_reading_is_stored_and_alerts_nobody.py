"""No ranges set: a vitals reading is stored and alerts nobody.

Owner decision 1 (2026-10-01), narrowed by D6 (2026-10-24): readings are judged
only against ranges a doctor set. Here none is set (every lookup finds nothing).
A plan no longer prescribes home-monitoring bounds, so there is nothing to judge
a reading against: no breach is computed, no alert reaches the patient or the
doctor, the response carries no `alerts`, and a routine patient reading no
longer enters the doctor's review queue as `vitals_submitted`. A nurse's
reading is stored the same way, with no `vitals_flags`.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.api.endpoints import nurse_visits, patient_vitals


class _Query:
    """Every lookup finds nothing: no live plan, no patient row."""

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args):
        return self

    def first(self):
        return None

    def all(self):
        return []


class _DB:
    def __init__(self):
        self.added = []
        self.committed = False

    def add(self, value):
        self.added.append(value)

    def commit(self):
        self.committed = True

    def refresh(self, value):
        value.id = 1

    def query(self, *_args, **_kwargs):
        return _Query()


@pytest.fixture
def sent(monkeypatch):
    from app.services import notification_router

    calls: list[tuple] = []

    def record(*args, **kwargs):
        calls.append((args, kwargs))

    async def record_async(*args, **kwargs):
        calls.append((args, kwargs))

    monkeypatch.setattr(notification_router, "notify", record)
    monkeypatch.setattr(notification_router, "notify_async", record_async)
    return calls


def test_no_ranges_set_a_patient_reading_is_stored_and_alerts_nobody(monkeypatch, sent):
    monkeypatch.setattr(patient_vitals, "_check_patient_access", lambda *_args: None)
    db = _DB()

    response = patient_vitals.create_vital_sign(
        patient_id=7,
        data=patient_vitals.VitalSignCreate(systolic_bp=210, diastolic_bp=120, heart_rate=150),
        current_user=SimpleNamespace(id=22, role="patient"),
        db=db,
        clinic_id=3,
    )

    assert db.committed is True and len(db.added) == 1
    assert response["systolic_bp"] == 210 and response["heart_rate"] == 150
    assert "alerts" not in response
    assert "alerts" not in patient_vitals.VitalSignResponse.model_fields
    assert sent == []


def test_no_ranges_set_a_nurse_reading_is_stored_and_alerts_nobody(monkeypatch, sent):
    visit = SimpleNamespace(id=51, patient_id=7, vitals=None, outcome=None)
    monkeypatch.setattr(nurse_visits, "_get_writable_visit", lambda *_args: visit)
    db = _DB()

    response = nurse_visits.record_vitals(
        visit_id=visit.id,
        vitals=nurse_visits.VitalsInput(blood_pressure="210/120", heart_rate=150),
        current_user=SimpleNamespace(id=31, role="nurse"),
        db=db,
    )

    assert db.committed is True and visit.vitals == {"blood_pressure": "210/120", "heart_rate": 150}
    assert response == {"message": "Vitals recorded", "visit_id": 51}
    assert "vitals_flags" not in nurse_visits.NurseVisitResponse.model_fields
    assert sent == []
