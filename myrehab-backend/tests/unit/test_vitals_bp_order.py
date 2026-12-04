import pytest
from pydantic import ValidationError

from app.api.endpoints.patient_vitals import VitalSignCreate


def test_diastolic_not_below_systolic_is_refused():
    with pytest.raises(ValidationError):
        VitalSignCreate(systolic_bp=80, diastolic_bp=120)
    with pytest.raises(ValidationError):
        VitalSignCreate(systolic_bp=100, diastolic_bp=100)


def test_normal_pair_passes():
    assert VitalSignCreate(systolic_bp=120, diastolic_bp=80).diastolic_bp == 80


def test_systolic_alone_passes():
    assert VitalSignCreate(systolic_bp=120).systolic_bp == 120
