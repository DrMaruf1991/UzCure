"""Real HTTP/ORM contracts for legacy services; no providers or clinical fixtures."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_current_clinic_id
from app.api.endpoints import service_hub
from app.db.database import get_db
from app.models.caregiver import CaregiverAlert, CaregiverLink
from app.models.doctor_patient import DoctorPatient
from app.models.rehab_plan import RehabPlan
from app.services import personalization as subject
from tests.fixture_schema import create_tables


class IsolatedSession(Session):
    def query(self, *entities, **kwargs):
        return super().query(*entities, **kwargs).enable_eagerloads(False)


@pytest.fixture
def boundary(tmp_path):
    engine = create_engine('sqlite:///' + str(tmp_path / 'service.db'),
                           connect_args={'check_same_thread': False})
    for model in (RehabPlan, DoctorPatient, CaregiverLink, CaregiverAlert):
        create_tables(engine, model)
    with IsolatedSession(engine) as db:
        db.add(DoctorPatient(id=1, doctor_id=7, patient_id=4, clinic_id=3, status='active'))
        db.commit()
        actor = SimpleNamespace(id=7, role='doctor', is_active=True)
        app = FastAPI()
        app.include_router(service_hub.router, prefix='/api/services')
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_current_user] = lambda: actor
        app.dependency_overrides[get_current_clinic_id] = lambda: 3
        with TestClient(app) as client:
            yield db, client, actor
    engine.dispose()


def plan(db, **overrides):
    values = dict(id=20, clinic_id=3, patient_id=4, doctor_id=7, status='delivered',
                  is_approved=True, is_current_version=True, diagnosis='Synthetic fixture',
                  plan_text='Synthetic fixture', version_number=1,
                  ai_raw_response={'safety_alerts': [{'alert': 'Recorded fixture alert',
                                                     'detail': 'Recorded fixture detail'}]})
    values.update(overrides)
    row = RehabPlan(**values)
    db.add(row)
    db.commit()
    return row


@pytest.mark.parametrize('age', [8, 39, 40, 70, 100])
def test_age_only_http_is_explicitly_unavailable(boundary, age):
    _, client, _ = boundary
    response = client.get('/api/services/personalization/age-adjustments', params={'age': age})
    assert response.status_code == 200
    body = response.json()
    assert body.get('status') == 'unavailable'
    assert body.get('code') == 'PATIENT_SPECIFIC_RECOMMENDATION_REQUIRED'
    assert body['age'] == age and body['adjustments'] is None


@pytest.mark.parametrize('environment', ['home', 'clinic', 'gym', 'outdoor'])
def test_environment_does_not_invent_equipment_or_suitability(boundary, environment):
    _, client, _ = boundary
    response = client.get('/api/services/personalization/environment', params={'environment': environment})
    assert response.status_code == 200
    body = response.json()
    assert body.get('status') == 'unavailable'
    for key in ('equipment', 'exercise_types', 'avoid', 'exercises'):
        assert body[key] is None


@pytest.mark.parametrize('kind', ['age', 'environment', 'pain', 'fatigue'])
def test_direct_consumers_cannot_bypass_evidence_boundary(kind):
    exercise = {'intensity': 10, 'duration_seconds': 100, 'rest_seconds': 20, 'sets': 4}
    original = exercise.copy()
    with pytest.raises(ValueError, match='patient-specific'):
        if kind == 'age':
            subject.get_age_adjustments(40)
        elif kind == 'environment':
            subject.get_environment_exercises(subject.EnvironmentType.HOME)
        else:
            context = subject.PatientPersonalization(age=35, pain_tolerance=3 if kind == 'pain' else 5,
                                                     fatigue_sensitivity=8 if kind == 'fatigue' else 5)
            subject.personalize_exercise(exercise, context)
    assert exercise == original


def test_missing_facts_are_not_invented_in_llm_context():
    assert subject.PatientPersonalization(age=35).to_ai_context() == 'Patient is 35 years old.'


def test_explicit_facts_remain_inputs_not_recommendations():
    context = subject.PatientPersonalization(age=35, pain_tolerance=3, fatigue_sensitivity=8,
                                            has_equipment=False, has_caregiver=True)
    text = context.to_ai_context()
    assert 'Pain tolerance: 3/10' in text and 'Fatigue sensitivity: 8/10' in text
    assert 'No special equipment available' in text and 'Has caregiver assistance' in text


@pytest.mark.parametrize('field,value,expected', [
    ('gender', 'recorded fixture gender', 'Gender: recorded fixture gender'),
    ('rest_day_preference', 'recorded fixture rest day', 'Preferred rest day: recorded fixture rest day'),
    ('trainer_gender_preference', 'recorded fixture trainer', 'Trainer gender preference: recorded fixture trainer'),
    ('preferred_language', 'uz-Cyrl', 'Preferred language: uz-Cyrl'),
])
def test_every_explicit_context_fact_survives(field, value, expected):
    context = subject.PatientPersonalization(age=35, **{field: value})
    assert expected in context.to_ai_context()


def test_known_false_and_zero_are_distinct_from_unknown():
    context = subject.PatientPersonalization(age=35, has_equipment=False, has_caregiver=False,
                                            pain_tolerance=0, fatigue_sensitivity=0)
    text = context.to_ai_context()
    assert 'No special equipment available' in text and 'No caregiver assistance available' in text
    assert 'Pain tolerance: 0/10' in text and 'Fatigue sensitivity: 0/10' in text
    unknown = subject.PatientPersonalization(age=35).to_ai_context()
    assert unknown == 'Patient is 35 years old.'


def test_current_published_safety_alert_is_served_with_provenance(boundary):
    db, client, _ = boundary
    plan(db)
    body = client.get('/api/services/safety/red-flags/4').json()
    assert body['has_red_flags'] is True
    assert body['red_flags'] == [{'alert': 'Recorded fixture alert', 'detail': 'Recorded fixture detail'}]
    assert body['plan_id'] == 20 and body['plan_version'] == 1
    assert body['status'] == 'recorded_alerts' and body['source'] == 'published_plan'


@pytest.mark.parametrize('raw', [None, {}, {'safety_alerts': []}, {'safety_alerts': 'malformed'},
                                 {'safety_alerts': [{'unexpected': 'hidden'}]}])
def test_unassessed_empty_or_malformed_is_never_all_clear(boundary, raw):
    db, client, _ = boundary
    plan(db, ai_raw_response=raw)
    body = client.get('/api/services/safety/red-flags/4').json()
    assert body['has_red_flags'] is None
    assert body['status'] == 'unavailable'


def test_no_plan_is_unknown(boundary):
    _, client, _ = boundary
    body = client.get('/api/services/safety/red-flags/4').json()
    assert body['has_red_flags'] is None and body['red_flags'] == []


@pytest.mark.parametrize('change', [dict(status='draft', is_approved=False),
                                    dict(clinic_id=9), dict(patient_id=8)])
def test_unpublished_or_other_scope_is_not_a_source(boundary, change):
    db, client, _ = boundary
    plan(db, **change)
    body = client.get('/api/services/safety/red-flags/4').json()
    assert body['has_red_flags'] is None and body['red_flags'] == []
    assert body['plan_id'] is None


def test_replaced_plan_does_not_leak_into_current_projection(boundary):
    db, client, _ = boundary
    plan(db, is_current_version=False)
    plan(db, id=21, ai_raw_response={'safety_alerts': []})
    body = client.get('/api/services/safety/red-flags/4').json()
    assert body['plan_id'] == 21 and body['red_flags'] == [] and body['has_red_flags'] is None


def test_current_empty_field_does_not_resurrect_legacy_flags(boundary):
    db, client, _ = boundary
    plan(db, ai_raw_response={'safety_alerts': []}, red_flags=['Stale legacy fixture'])
    assert client.get('/api/services/safety/red-flags/4').json()['red_flags'] == []


def test_legacy_recorded_flag_is_preserved_without_inference(boundary):
    db, client, _ = boundary
    plan(db, ai_raw_response=None, red_flags=['Recorded legacy fixture'])
    body = client.get('/api/services/safety/red-flags/4').json()
    assert body['has_red_flags'] is True
    assert body['red_flags'] == [{'alert': 'Recorded legacy fixture'}]


@pytest.mark.parametrize('role,actor_id', [('admin', 7), ('doctor', 99)])
def test_real_access_guard_still_denies_nonclinical_or_unassigned_actor(boundary, role, actor_id):
    db, client, actor = boundary
    plan(db)
    actor.id, actor.role = actor_id, role
    response = client.get('/api/services/safety/red-flags/4')
    assert response.status_code == 403 and 'Recorded fixture' not in response.text


@pytest.mark.parametrize('allowed', [True, False])
def test_caregiver_receives_only_existing_granted_alert_feed(boundary, allowed):
    db, client, actor = boundary
    actor.id, actor.role = 12, 'caregiver'
    db.add(CaregiverLink(id=1, patient_id=4, caregiver_user_id=12, is_active=True,
                         caregiver_name='Synthetic caregiver', caregiver_phone='synthetic',
                         accepted_at=datetime.now(timezone.utc), can_receive_alerts=allowed))
    db.add(CaregiverAlert(id=1, caregiver_link_id=1, patient_id=4, alert_type='red_flag',
                          title='Granted fixture', message='Granted detail'))
    plan(db)
    body = client.get('/api/services/safety/red-flags/4').json()
    assert body['source'] == 'caregiver_alert_feed'
    assert body['plan_id'] is None
    assert body['has_red_flags'] is (True if allowed else None)
    assert 'Recorded fixture' not in str(body)
