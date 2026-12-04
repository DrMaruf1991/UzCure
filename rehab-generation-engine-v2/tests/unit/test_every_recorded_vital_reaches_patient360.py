"""OM-86 / E5-6 (vitals): every recorded vital-sign field reaches Patient360.

patient_repo._build_clinical_context copied a hand-written list of 13 vital-sign columns and the
Patient360 snapshot allow-list repeated it, so `bmi`, `map_mmhg` (mean arterial pressure) and the
device's `measurement_quality` flag were recorded for the patient and never shown to Call 1. The
projection now follows the table: every column is sent except the row/patient/recorder/device
identities and the audit insert time, and the snapshot labels every projected field. A column added
to the table later is projected without a code change, or this test names it.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

from app.features.plan_generation.infrastructure import patient_context_snapshot as snapshot
from app.features.plan_generation.infrastructure.patient_repo import _build_clinical_context
from app.models.patient_vital_sign import PatientVitalSign

# Identities and audit bookkeeping, never a fact about the reading.
RECORD_ONLY = {"id", "patient_id", "recorded_by", "device_id", "created_at"}


def _row() -> SimpleNamespace:
    values = {}
    for column in PatientVitalSign.__table__.columns:
        values[column.key] = f"recorded-{column.key}"
    values.update(
        systolic_bp=131, diastolic_bp=82, heart_rate=68, respiratory_rate=16, spo2=97,
        temperature=Decimal("36.8"), blood_glucose=Decimal("6.1"), weight_kg=Decimal("71.0"),
        height_cm=Decimal("172.0"), bmi=Decimal("24.0"), map_mmhg=98, is_resting=True,
        measurement_quality="motion_artefact",
        recorded_at=datetime(2026, 8, 3, 9, 0, tzinfo=timezone.utc),
        created_at=datetime(2026, 8, 3, 9, 1, tzinfo=timezone.utc),
        id=11, patient_id=5, recorded_by=3, device_id=9,
    )
    return SimpleNamespace(**values)


def test_every_clinical_vital_column_is_projected():
    entry = _build_clinical_context(vitals=[_row()])["recent_vitals"][0]
    clinical = {c.key for c in PatientVitalSign.__table__.columns} - RECORD_ONLY
    assert clinical - set(entry) == set(), "recorded vital fields dropped before Call 1"
    assert set(entry) - clinical == set()
    assert entry["bmi"] == "24.0" and entry["map_mmhg"] == 98
    assert entry["measurement_quality"] == "motion_artefact"


def test_no_identity_or_audit_column_is_projected():
    entry = _build_clinical_context(vitals=[_row()])["recent_vitals"][0]
    assert RECORD_ONLY.isdisjoint(entry)


def test_the_snapshot_labels_every_projected_vital():
    label, fields = snapshot._CONTEXT_LISTS["recent_vitals"]
    labelled = {key for key, _ in fields}
    clinical = {c.key for c in PatientVitalSign.__table__.columns} - RECORD_ONLY
    assert clinical - labelled == set(), "projected vitals the snapshot never sends"
