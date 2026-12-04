"""Actual local PostgreSQL temporal projection consequences; no provider calls."""
from __future__ import annotations

import copy
import os
from datetime import date, timedelta

import pytest
from sqlalchemy import text

from tests.features.plan_generation.api.current_plan_fixture import review_fields
from tests.features.plan_generation.api.test_approval import (
    _disable_rate_limit, _seed_fk_targets, _seed_succeeded_job, client, db_session,
)
from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
from app.models.patient_medication import PatientMedication
from app.models.plan_generation_job import PlanGenerationJob
from app.models.rehab_plan import RehabPlan
from app.services.medication_schedule import medication_slots_on

pytestmark = [pytest.mark.integration, pytest.mark.skipif(
    'sqlite' in os.environ.get('DATABASE_URL', 'sqlite:///'),
    reason='Requires a dedicated disposable PostgreSQL test database',
)]


def _episode(db, *, duration='4 weeks', medication=None):
    job_id = _seed_succeeded_job(db)
    job = db.get(PlanGenerationJob, job_id)
    result = copy.deepcopy(job.result_json)
    result['phases'] = result['phases'][:1]
    result['phases'][0]['duration'] = duration
    result['plan_metadata']['total_duration_weeks'] = 4
    result['plan_metadata']['total_duration_days'] = 28
    result['__meta']['exercise_provenance'] = result['__meta']['exercise_provenance'][:1]
    result['medication_schedule'] = [medication] if medication else []
    # Approval and activation release only a clinical master with four READY
    # presentations; the master is made from the final body, as production does.
    job.result_json = current_presentations(result)
    db.commit()
    return job_id, result


def _activate(client, job_id):
    return client.post(f'/api/plans/jobs/{job_id}/approve-activate', json={
        'expected_patient_id': 1, 'expected_edit_count': 0, **review_fields(client, job_id),
    })


@pytest.mark.parametrize('duration', ['4 weeks', '4 недели', '4 hafta', '4 ҳафта'])
def test_atomic_activation_persists_exact_four_week_duration_in_each_language(client, db_session, duration):
    job_id, source = _episode(db_session, duration=duration)
    response = _activate(client, job_id)
    assert response.status_code == 201, response.text
    plan_id = response.json()['plan_id']
    row = db_session.execute(text(
        'SELECT expected_duration_days FROM rehab_phases WHERE plan_id=:plan_id'
    ), {'plan_id': plan_id}).one()
    assert row.expected_duration_days == 28
    db_session.expire_all()
    plan = db_session.get(RehabPlan, plan_id)
    assert plan.ai_raw_response['phases'][0]['duration'] == source['phases'][0]['duration']
    assert plan.delivered_at is not None
    assert db_session.execute(text('SELECT count(*) FROM daily_tasks')).scalar() > 0


def test_unknown_phase_duration_is_stored_as_unknown_and_cannot_create_patient_tasks(client, db_session):
    job_id, source = _episode(db_session, duration='until reassessment')
    approved = client.post(f'/api/plans/jobs/{job_id}/approve', json={
        'expected_edit_count': 0, **review_fields(client, job_id),
    })
    assert approved.status_code == 201, approved.text
    plan_id = approved.json()['plan_id']
    assert db_session.execute(text(
        'SELECT expected_duration_days FROM rehab_phases WHERE plan_id=:plan_id'
    ), {'plan_id': plan_id}).scalar() is None
    db_session.expire_all()
    assert db_session.get(RehabPlan, plan_id).ai_raw_response['phases'][0]['duration'] == source['phases'][0]['duration']
    delivered = client.post(f'/api/plans/{plan_id}/deliver', json={})
    assert delivered.status_code == 409, delivered.text
    db_session.expire_all()
    assert db_session.get(RehabPlan, plan_id).delivered_at is None
    assert db_session.execute(text('SELECT count(*) FROM daily_tasks')).scalar() == 0


def test_atomic_unknown_duration_rolls_back_instead_of_inventing_fourteen_days(client, db_session):
    job_id, _ = _episode(db_session, duration='until reassessment')
    response = _activate(client, job_id)
    # The refusal is the unknown duration, not a missing release prerequisite.
    assert response.status_code == 409, response.text
    assert 'duration' in response.text.lower(), response.text
    db_session.expire_all()
    job = db_session.get(PlanGenerationJob, job_id)
    assert job.status == 'succeeded' and job.plan_id is None
    for table in ('rehab_plans', 'rehab_phases', 'daily_tasks', 'plan_activation_receipts'):
        assert db_session.execute(text(f'SELECT count(*) FROM {table}')).scalar() == 0


@pytest.mark.parametrize('clock,expressions,slots', [
    ('with breakfast', ['with breakfast'], []),
    ('08:00', ['08:00', 'after evening meal'], []),
    ('08:00 PM', ['08:00 PM'], ['20:00']),
])
def test_medication_projection_preserves_source_and_never_invents_partial_clock_slots(client, db_session, clock, expressions, slots):
    medication = {
        'medication': 'Synthetic medication proposal', 'dose': 'Recorded dose',
        'time': clock, 'dose_times': expressions, 'frequency': 'Every other day',
        'instructions': 'Recorded administration instructions',
        'duration': 'Until the recorded review', 'notes': 'Separate clinician note remains available',
    }
    job_id, _ = _episode(db_session, medication=medication)
    response = _activate(client, job_id)
    assert response.status_code == 201, response.text
    db_session.expire_all()
    plan = db_session.get(RehabPlan, response.json()['plan_id'])
    assert plan.ai_raw_response['medication_schedule'] == [medication]
    proposal = db_session.query(PatientMedication).one()
    assert proposal.dose_times == slots
    assert proposal.frequency == medication['frequency']
    assert proposal.is_active is False and proposal.reconciliation_status == 'pending'
    assert proposal.source == 'ai_plan'
    original = {key: medication[key] for key in ('time', 'dose_times', 'frequency', 'duration', 'instructions', 'notes')}
    assert proposal.schedule_source_json == {'version': 1, 'source': original, 'configurations': []}
    raw = db_session.execute(text('SELECT schedule_source_json FROM patient_medications WHERE id=:id'), {'id': proposal.id}).scalar()
    # PostgreSQL's encrypted BYTEA column is returned by psycopg as memoryview.
    assert isinstance(raw, (bytes, memoryview))
    ciphertext = bytes(raw)
    assert medication['notes'].encode() not in ciphertext
    assert medication['instructions'].encode() not in ciphertext


def _assigned_medication(client, db_session, *, duration):
    # The assignment is `_seed_fk_targets`'s own since P2-T10 (job routes
    # re-check the doctor's current assignment); a second live row is refused.
    medication = {'medication': 'Synthetic medication proposal', 'dose': 'Recorded dose',
        'time': '08:00', 'dose_times': ['08:00'], 'frequency': 'daily',
        'instructions': 'Original administration instructions', 'duration': duration,
        'notes': 'Original clinical note'}
    job_id, _ = _episode(db_session, medication=medication)
    activated = _activate(client, job_id)
    assert activated.status_code == 201, activated.text
    db_session.expire_all()
    med = db_session.query(PatientMedication).one()
    return med.id, copy.deepcopy(med.schedule_source_json['source'])


def test_unprojectable_course_requires_explicit_configuration_without_erasing_source(client, db_session):
    med_id, original = _assigned_medication(client, db_session, duration='1 month')
    # An unprojectable course cannot resolve a schedule, so activating it is now
    # a deliberate act: the doctor says so. Reconciliation is also what puts the
    # drug into the next plan's Patient360 snapshot, which is why the
    # door stays open rather than being shut.
    refused = client.post(f'/api/patient-medications/1/{med_id}/reconcile', json={'action': 'confirm'})
    assert refused.status_code == 422, refused.text
    assert refused.json()['error']['code'] == 'MEDICATION_SCHEDULE_REQUIRES_CONFIGURATION'
    reconciled = client.post(
        f'/api/patient-medications/1/{med_id}/reconcile',
        json={'action': 'confirm', 'activate_without_schedule': True},
    )
    assert reconciled.status_code == 200, reconciled.text
    assert reconciled.json()['is_active'] is True and reconciled.json()['schedule_requires_configuration'] is True
    db_session.expire_all()
    med = db_session.get(PatientMedication, med_id)
    # The columns are DATE, as the migrated schema has them (DD-1): the stored
    # bound IS the clinic calendar day.
    assert type(med.start_date) is date
    day = med.start_date
    assert medication_slots_on(med, day) == []
    note_only = client.patch(f'/api/patient-medications/1/{med_id}/schedule', json={'notes': 'Updated review note'})
    assert note_only.status_code == 200 and note_only.json()['schedule_requires_configuration'] is True
    configured = client.patch(f'/api/patient-medications/1/{med_id}/schedule', json={'course_is_ongoing': True})
    assert configured.status_code == 200, configured.text
    assert configured.json()['schedule_requires_configuration'] is False
    assert configured.json()['schedule_source'] == original
    db_session.expire_all()
    med = db_session.get(PatientMedication, med_id)
    assert med.schedule_source_json['source'] == original
    assert med.schedule_source_json['configurations'][-1]['doctor_id'] == 7
    assert med.schedule_source_json['configurations'][-1]['course_configured'] is True
    assert medication_slots_on(med, day) == ['08:00']


def test_seven_day_source_course_creates_seven_inclusive_reminder_dates_after_reconciliation(client, db_session):
    med_id, original = _assigned_medication(client, db_session, duration='7 days')
    med = db_session.get(PatientMedication, med_id)
    assert type(med.start_date) is date and type(med.end_date) is date  # DD-1
    assert (med.end_date - med.start_date).days == 6
    reply = client.post(f'/api/patient-medications/1/{med_id}/reconcile', json={'action': 'confirm'})
    assert reply.status_code == 200, reply.text
    db_session.expire_all()
    med = db_session.get(PatientMedication, med_id)
    start = med.start_date
    slots = [medication_slots_on(med, start + timedelta(days=offset)) for offset in range(9)]
    assert slots == [['08:00']] * 7 + [[], []]
    assert med.schedule_source_json['source'] == original
