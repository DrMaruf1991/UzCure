"""Dated clinical facts survive the chart API and remain enrollment-scoped."""
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.models.baseline_assessment import BaselineAssessment
from app.models.patient_allergy import PatientAllergy
from app.models.patient_lab_result import PatientLabResult
from app.schemas.responses import PatientChart
from app.services.patient_chart_service import _build_context


def test_context_preserves_false_zero_history_allergy_and_lab_provenance():
    stamp=datetime(2025, 1, 2, 3, 4, tzinfo=timezone.utc)
    patient=SimpleNamespace(id=42,clinic_id=7,diagnosis='Old stroke',updated_at=stamp,has_caregiver=True,caregiver_relationship='daughter')
    baseline=BaselineAssessment(primary_diagnosis='Recorded stroke',functional_level='assisted',baseline_pain=0,red_flags={'chest_pain':False},medications=[{'name':'apixaban','dose':'5 mg twice daily'}],patient_goals='Walk to garden',walking_aid='cane',updated_at=stamp)
    allergy=SimpleNamespace(allergen='latex',allergy_type='MATERIAL',severity='SEVERE',reported_at=stamp)
    lab=SimpleNamespace(test_name='creatinine',value=Decimal('1.230'),unit='mg/dL',reference_min=Decimal('0.600'),reference_max=Decimal('1.100'),is_abnormal=True,abnormal_direction='HIGH',notes='Recorded after operation',collected_at=stamp)
    db=MagicMock()
    def query(model):
        result=MagicMock()
        result.filter.return_value=result
        result.order_by.return_value=result
        result.first.return_value=baseline if model is BaselineAssessment else None
        result.all.return_value=[allergy] if model is PatientAllergy else [lab] if model is PatientLabResult else []
        return result
    db.query.side_effect=query
    clinical,rehab=_build_context(db,patient,7)
    api=PatientChart(patient_id=42,clinical_context=clinical,rehabilitation_context=rehab).model_dump(mode='json')
    items={x['field']:x for x in api['clinical_context']+api['rehabilitation_context']}
    # Patient360 renders recorded values only for an explicit present/stale
    # state; omitting this made real values disappear as unknown.
    assert items and all(item.get('field_state') == 'present' for item in items.values())
    assert items['red_flags']['value']=={'chest_pain':False}
    assert items['baseline_pain']['value']==0
    assert items['medications']['value'][0]['dose']=='5 mg twice daily'
    assert items['medications']['source']=='baseline_assessment'
    assert items['medications']['observed_at'].startswith('2025-01-02')
    assert items['allergy']['value']['allergen']=='latex'
    assert items['investigation']['value']['value']=='1.230'
    assert items['investigation']['value']['unit']=='mg/dL'
    assert items['walking_aid']['value']=='cane'
    assert items['patient_goals']['value']=='Walk to garden'


def test_context_rejects_wrong_clinic_before_source_queries():
    db=MagicMock()
    with pytest.raises(ValueError,match='clinic'):
        _build_context(db,SimpleNamespace(id=42,clinic_id=7),8)
    db.query.assert_not_called()


def test_context_does_not_claim_unavailable_sources_are_recorded():
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None
    db.query.return_value.filter.return_value.order_by.return_value.all.return_value = []
    patient = SimpleNamespace(id=42, clinic_id=7, diagnosis=None, has_caregiver=False,
                              caregiver_relationship=None, updated_at=None)
    assert _build_context(db, patient, 7) == ([], [])
