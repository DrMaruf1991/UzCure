"""Fail closed on unproven clinical timing across lifecycle boundaries."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import pytest
from app.features.plan_generation.infrastructure import clinical_stages as module
from tests.fixture_schema import create_tables

BASE = datetime(2026, 9, 24, 7, tzinfo=timezone.utc)


def clinical(seq, seconds, state):
    return SimpleNamespace(id=seq, at=BASE+timedelta(seconds=seconds), event_type='clinical_stage', from_state='running', to_state='running', meta={'stage':'verify_complete_artifact','state':state})


def lifecycle(seq, seconds, event_type, from_state, to_state):
    return SimpleNamespace(id=seq, at=BASE+timedelta(seconds=seconds), event_type=event_type, from_state=from_state, to_state=to_state, meta={})


def project(monkeypatch, events):
    monkeypatch.setattr(module, '_projection_events', lambda db, job: events)
    return next(row for row in module.clinical_stages(None, 'synthetic-review') if row['id']=='verify_complete_artifact')


@pytest.mark.parametrize('tail', [
    [clinical(3, 1000, 'done')],
    [lifecycle(3, 990, 'claimed', 'queued', 'running'), clinical(4, 995, 'active'), clinical(5, 1000, 'done')],
])
def test_later_terminal_cannot_certify_interrupted_interval(monkeypatch, tail):
    row = project(monkeypatch, [clinical(1, 0, 'active'), lifecycle(2, 10, 'released', 'running', 'queued'), *tail])
    assert row['timing_complete'] is False
    assert row['active_seconds'] is None


@pytest.mark.parametrize('events', [
    [clinical(1, 0, 'active'), clinical(2, 5, 'active'), clinical(3, 10, 'done')],
    [clinical(1, 10, 'done')],
    [clinical(1, 10, 'active'), clinical(2, 5, 'done')],
])
def test_ambiguous_or_invalid_boundary_is_unknown(monkeypatch, events):
    row = project(monkeypatch, events)
    assert row['timing_complete'] is False
    assert row['active_seconds'] is None


def test_new_claim_without_recorded_prior_release_cannot_bridge_open_interval(monkeypatch):
    row = project(monkeypatch, [
        lifecycle(1, 0, 'claimed', 'queued', 'running'), clinical(2, 1, 'active'),
        lifecycle(3, 1000, 'claimed', 'queued', 'running'), clinical(4, 1010, 'done'),
    ])
    assert row['timing_complete'] is False
    assert row['active_seconds'] is None


def test_closed_failed_interval_plus_new_attempt_excludes_idle(monkeypatch):
    row = project(monkeypatch, [
        clinical(1, 0, 'active'), clinical(2, 10, 'failed'),
        lifecycle(3, 10, 'failed', 'running', 'failed'),
        lifecycle(4, 1000, 'claimed', 'queued', 'running'),
        clinical(5, 1001, 'active'), clinical(6, 1005, 'done'),
    ])
    assert row['timing_complete'] is True
    assert row['active_seconds'] == 14


def test_retry_reauthoring_records_second_actual_start_in_durable_db():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from app.models.plan_generation_event import PlanGenerationEvent
    from app.features.plan_generation.infrastructure.job_repo import _add_event
    engine = create_engine('sqlite://')
    create_tables(engine, PlanGenerationEvent)
    with Session(engine) as db:
        _add_event(db, job_id='synthetic-retry', from_state='queued', to_state='running', event_type='claimed')
        db.commit()
        module.advance_clinical_stage(db, 'synthetic-retry', 'author_grounded_rehabilitation_plan')
        db.commit()
        module.advance_clinical_stage(db, 'synthetic-retry', 'validate_prescriptions')
        module.finish_clinical_stage(db, 'synthetic-retry', 'failed')
        db.commit()
        _add_event(db, job_id='synthetic-retry', from_state='failed', to_state='queued', event_type='manual_retry', meta={'reset_from': 'authoring'})
        _add_event(db, job_id='synthetic-retry', from_state='queued', to_state='running', event_type='claimed')
        db.commit()
        # This is an actual repeated stage report; current writer suppresses it.
        module.advance_clinical_stage(db, 'synthetic-retry', 'author_grounded_rehabilitation_plan')
        db.commit()
        starts = [row for row in db.query(PlanGenerationEvent).order_by(PlanGenerationEvent.id).all()
                  if row.event_type == 'clinical_stage' and row.meta.get('stage') == 'author_grounded_rehabilitation_plan' and row.meta.get('state') == 'active']
        assert len(starts) == 2, 'A real repeated author stage report was suppressed across claims.'
    engine.dispose()


def test_historical_reauthor_reset_without_new_boundary_is_unknown(monkeypatch):
    events = [
        lifecycle(1, 0, 'claimed', 'queued', 'running'),
        SimpleNamespace(**{**vars(clinical(2, 1, 'active')), 'meta': {'stage':'author_grounded_rehabilitation_plan','state':'active'}}),
        SimpleNamespace(**{**vars(clinical(3, 10, 'done')), 'meta': {'stage':'author_grounded_rehabilitation_plan','state':'done'}}),
        lifecycle(4, 20, 'failed', 'running', 'failed'),
        lifecycle(5, 1000, 'manual_retry', 'failed', 'queued'),
        lifecycle(6, 1001, 'claimed', 'queued', 'running'),
        clinical(7, 1100, 'active'), clinical(8, 1110, 'done'),
    ]
    events[4].meta = {'reset_from': 'authoring'}
    monkeypatch.setattr(module, '_projection_events', lambda db, job: events)
    author = next(row for row in module.clinical_stages(None, 'historical') if row['id']=='author_grounded_rehabilitation_plan')
    assert author['timing_complete'] is False
    assert author['active_seconds'] is None


@pytest.mark.parametrize('reset_from,stage', [('authoring','author_grounded_rehabilitation_plan'), ('evidence','retrieve_evidence')])
def test_later_retry_cannot_erase_historical_missing_boundary(monkeypatch, reset_from, stage):
    def boundary(seq, seconds, state):
        row = clinical(seq, seconds, state)
        row.meta = {'stage': stage, 'state': state}
        return row
    retry_one = lifecycle(4, 1000, 'manual_retry', 'failed', 'queued')
    retry_one.meta = {'reset_from': reset_from}
    retry_two = lifecycle(7, 2000, 'manual_retry', 'failed', 'queued')
    retry_two.meta = {'reset_from': reset_from}
    events = [
        boundary(1, 0, 'active'), boundary(2, 10, 'done'),
        lifecycle(3, 20, 'failed', 'running', 'failed'), retry_one,
        lifecycle(5, 1001, 'claimed', 'queued', 'running'),
        lifecycle(6, 1010, 'failed', 'running', 'failed'), retry_two,
        lifecycle(8, 2001, 'claimed', 'queued', 'running'),
        boundary(9, 2002, 'active'), boundary(10, 2010, 'done'),
    ]
    monkeypatch.setattr(module, '_projection_events', lambda db, job: events)
    row = next(row for row in module.clinical_stages(None, 'historical') if row['id']==stage)
    assert row['timing_complete'] is False
    assert row['active_seconds'] is None
