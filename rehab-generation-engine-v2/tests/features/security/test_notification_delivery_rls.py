"""Reproduce job 88d03c7e: clinic-scoped worker lost its completion notice.

Run the real notification router with PostgreSQL policies and a non-owner role.
Both worker -> doctor and doctor -> patient must work without widening inbox reads.
"""
import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.db.database import SessionLocal, engine
from app.db.rls_session import (
    get_current_user, install_rls_session_listener, reset_current_clinic,
    reset_current_user, set_current_clinic, set_current_user,
)
from app.models.clinic import Clinic
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.patient import Patient
from app.models.user import User
from app.services.notification_router import notify, notify_async

pytestmark = [pytest.mark.integration, pytest.mark.skipif(
    'postgresql' not in os.environ.get('TEST_DATABASE_URL', ''), reason='real PostgreSQL required',
)]
ROLE = 'notification_delivery_test_role'


@pytest.fixture
def delivery_db():
    with SessionLocal() as admin:
        admin.add_all([Clinic(id=i, slug=f'notification-{i}', name=f'Clinic {i}') for i in (1, 2)])
        admin.add_all([User(id=i, phone=f'+99899007000{i}', full_name=f'Synthetic {i}',
                           role='doctor' if i in (1, 2) else 'patient') for i in (1, 2, 3, 4)])
        admin.flush()
        admin.add_all([DoctorClinicMembership(doctor_user_id=i, clinic_id=i, status='active')
                       for i in (1, 2)])
        admin.add_all([Patient(id=i, user_id=i+2, clinic_id=i, enrollment_status='active')
                       for i in (1, 2)])
        admin.commit()
    with engine.begin() as conn:
        if not conn.execute(text('SELECT 1 FROM pg_roles WHERE rolname=:role'), {'role': ROLE}).scalar():
            conn.execute(text(f"CREATE ROLE {ROLE} LOGIN PASSWORD 'isolated-notification-test' NOSUPERUSER NOBYPASSRLS"))
        conn.execute(text(f'GRANT USAGE ON SCHEMA public TO {ROLE}'))
        conn.execute(text(f'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {ROLE}'))
        conn.execute(text(f'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {ROLE}'))
    app_engine = create_engine(engine.url.set(username=ROLE, password='isolated-notification-test'))
    factory = sessionmaker(bind=app_engine, expire_on_commit=False)
    install_rls_session_listener(factory)
    clinic = set_current_clinic(1)
    user = set_current_user(None)
    with factory() as db:
        assert db.execute(text('SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname=current_user')).scalar() is False
        yield db
    reset_current_user(user)
    reset_current_clinic(clinic)
    app_engine.dispose()


@pytest.mark.parametrize('actor', [None, 1, 3])
@pytest.mark.parametrize('recipient,event_type', [(1, 'plan_pending_approval'), (3, 'plan_delivered')])
def test_recipient_delivery_persists_and_restores_the_callers_inbox(delivery_db, actor, recipient, event_type):
    db = delivery_db
    set_current_user(actor)
    db.rollback()
    result = notify(db, event_type, patient_id=1, doctor_user_id=recipient,
                    title='Synthetic plan event', body='Ready for review', dedup_ref_key='recorded-job')
    assert result['errors'] == []
    assert 'db_notification' in result['channels_succeeded']
    assert get_current_user() == actor
    assert db.execute(text("SELECT NULLIF(current_setting('app.user_id', true),'')")).scalar() == (str(actor) if actor else None)
    own_rows = db.execute(text('SELECT user_id FROM notifications')).scalars().all()
    assert own_rows == ([recipient] if actor == recipient else [])
    with SessionLocal() as admin:
        assert admin.execute(text('SELECT user_id, patient_id FROM notifications')).all() == [(recipient, 1)]


def test_cross_clinic_target_is_rejected_and_not_reported_successful(delivery_db):
    result = notify(delivery_db, 'plan_pending_approval', patient_id=1, doctor_user_id=2,
                    title='Must be rejected', dedup_ref_key='cross-clinic')
    assert result['errors']
    assert result['channels_succeeded'] == []
    assert get_current_user() is None
    with SessionLocal() as admin:
        assert admin.execute(text('SELECT count(*) FROM notifications')).scalar() == 0


@pytest.mark.asyncio
async def test_async_worker_notification_survives_commit(delivery_db):
    result = await notify_async(delivery_db, 'plan_pending_approval', patient_id=1,
                                doctor_user_id=1, title='Asynchronous completion')
    assert result['errors'] == []
    assert 'db_notification' in result['channels_succeeded']
    assert get_current_user() is None


def test_commit_failure_does_not_claim_delivery(delivery_db, monkeypatch):
    original_commit = delivery_db.commit
    def unavailable():
        raise RuntimeError('injected transient database commit failure')
    monkeypatch.setattr(delivery_db, 'commit', unavailable)
    with pytest.raises(RuntimeError, match='injected transient database commit failure'):
        notify(delivery_db, 'plan_pending_approval', patient_id=1,
               doctor_user_id=1, title='Commit must fail')
    assert get_current_user() is None
    # Recovery uses the same event identity. The failed transaction must not
    # leave a dedup receipt that silently discards the replacement delivery.
    monkeypatch.setattr(delivery_db, 'commit', original_commit)
    delivery_db.rollback()  # the caller owns a failed BUSINESS transaction
    recovered = notify(delivery_db, 'plan_pending_approval', patient_id=1,
                       doctor_user_id=1, title='Commit recovered')
    assert recovered['errors'] == []
    assert 'db_notification' in recovered['channels_succeeded']
    with SessionLocal() as admin:
        assert admin.execute(text('SELECT count(*) FROM notifications')).scalar() == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('via_router', [False, True])
async def test_patient_delivery_state_update_after_commit_is_scoped(delivery_db, via_router):
    from app.services.notification_service import NotificationService
    set_current_user(1)
    delivery_db.rollback()
    if via_router:
        result = await notify_async(delivery_db, 'plan_delivered', patient_id=1,
                                    doctor_user_id=1, title='Approved synthetic plan')
        assert result['errors'] == []
    else:
        result = await NotificationService(delivery_db).send_notification(
            user_id=3, patient_id=1, title='Approved synthetic plan', push=False,
        )
        assert result['delivery_state'] == 'skipped'
    assert get_current_user() == 1
    with SessionLocal() as admin:
        rows = admin.execute(text('SELECT user_id, delivery_state FROM notifications')).all()
        assert rows == [(3, 'skipped')]
    assert delivery_db.execute(text('SELECT count(*) FROM notifications')).scalar() == 0


def test_caregiver_fanout_restores_doctor_recipient_and_actor(delivery_db):
    from app.models.caregiver import CaregiverLink
    with SessionLocal() as admin:
        admin.add(User(id=5, phone='+998990070005', full_name='Synthetic caregiver', role='caregiver'))
        admin.flush()
        admin.add(CaregiverLink(patient_id=1, caregiver_user_id=5, relation_type='family',
                                caregiver_name='Synthetic caregiver',
                                is_active=True, can_receive_alerts=True))
        admin.commit()
    result = notify(delivery_db, 'adherence_summary', patient_id=1,
                    doctor_user_id=1, title='Synthetic reminder', body='Doctor and caregiver')
    assert result['errors'] == []
    assert {'db_notification', 'caregiver'}.issubset(result['channels_succeeded'])
    assert get_current_user() is None
    with SessionLocal() as admin:
        assert admin.execute(text('SELECT count(*) FROM caregiver_alerts')).scalar() == 1
    assert delivery_db.execute(text('SELECT count(*) FROM caregiver_alerts')).scalar() == 0


def test_delivery_does_not_flush_unrelated_caller_changes_under_recipient(delivery_db):
    set_current_user(1)
    delivery_db.rollback()
    notify(delivery_db, 'plan_pending_approval', patient_id=1, doctor_user_id=1, title='Doctor notice')
    from app.models.notification import Notification
    own_notice = delivery_db.query(Notification).one()
    own_notice.body = 'Doctor edit remains owned by Doctor'
    delivered = notify(delivery_db, 'plan_delivered', patient_id=1, title='Patient notice')
    assert delivered['errors'] == []
    assert get_current_user() == 1
    with SessionLocal() as admin:
        assert admin.execute(text('SELECT body FROM notifications WHERE user_id=1')).scalar() == 'Doctor edit remains owned by Doctor'


@pytest.mark.parametrize('model_id,model_name', [('', ''), ('2', 'Wrong Patient')])
def test_generated_identity_uses_authoritative_same_clinic_patient(delivery_db, model_id, model_name):
    from types import SimpleNamespace
    from app.features.plan_generation.infrastructure.patient_identity import bind_plan_patient_identity
    plan = SimpleNamespace(plan_metadata=SimpleNamespace(patient_id=model_id, patient_name=model_name))
    bind_plan_patient_identity(delivery_db, plan, patient_id=1, clinic_id=1)
    assert plan.plan_metadata.patient_id == '1'
    assert plan.plan_metadata.patient_name == 'Synthetic 3'


def test_generated_identity_never_resolves_patient_from_another_clinic(delivery_db):
    from types import SimpleNamespace
    from app.features.plan_generation.infrastructure.patient_identity import bind_plan_patient_identity
    from app.features.plan_generation.domain.errors import PatientNotFound
    plan = SimpleNamespace(plan_metadata=SimpleNamespace(patient_id='', patient_name=''))
    with pytest.raises(PatientNotFound):
        bind_plan_patient_identity(delivery_db, plan, patient_id=2, clinic_id=1)
    assert plan.plan_metadata.patient_id == ''


def test_ineligible_caregiver_does_not_destroy_doctor_delivery(delivery_db):
    """Independent challenge F1: a denied sibling must not poison the batch."""
    from app.models.caregiver import CaregiverLink
    with SessionLocal() as admin:
        admin.add(User(id=6, phone='+998990070006', full_name='Synthetic caregiver', role='caregiver'))
        admin.flush()
        admin.add(CaregiverLink(patient_id=1, caregiver_user_id=6, relation_type='family',
                                caregiver_name='Synthetic caregiver', is_active=True, can_receive_alerts=True))
        admin.execute(text("UPDATE patients SET enrollment_status='discharged' WHERE id=1"))
        admin.commit()
    result = notify(delivery_db, 'adherence_summary', patient_id=1, doctor_user_id=1, title='Adherence')
    with SessionLocal() as admin:
        assert admin.execute(text('SELECT count(*) FROM notifications WHERE user_id=1')).scalar() == 1
        assert admin.execute(text('SELECT count(*) FROM caregiver_alerts')).scalar() == 0
    assert 'db_notification' in result['channels_succeeded']


def test_delivery_failure_keeps_callers_pending_business_edit(delivery_db, monkeypatch):
    """Independent challenge F2: notification failure cannot erase a caller edit."""
    from app.models.notification import Notification
    set_current_user(1)
    delivery_db.rollback()
    notify(delivery_db, 'plan_pending_approval', patient_id=1, doctor_user_id=1, title='Doctor notice')
    own = delivery_db.query(Notification).one()
    own.body = 'Caller business edit must survive'
    commit = delivery_db.commit
    def failing_commit():
        raise RuntimeError('Injected delivery commit failure')
    with monkeypatch.context() as fault:
        fault.setattr(delivery_db, 'commit', failing_commit)
        with pytest.raises(RuntimeError, match='Injected delivery commit failure'):
            notify(delivery_db, 'plan_delivered', patient_id=1, title='Patient notice')
    commit()
    with SessionLocal() as admin:
        assert admin.execute(text('SELECT body FROM notifications WHERE user_id=1')).scalar() == 'Caller business edit must survive'


@pytest.mark.asyncio
async def test_async_delivery_commits_business_once_and_retry_does_not_duplicate(delivery_db, monkeypatch):
    """The old async path committed notification, receipt and outer work separately."""
    commit = delivery_db.commit
    attempts = 0
    def count_commit():
        nonlocal attempts
        attempts += 1
        return commit()
    with monkeypatch.context() as fault:
        fault.setattr(delivery_db, 'commit', count_commit)
        first = await notify_async(delivery_db, 'patient_alert', patient_id=1,
                                   doctor_user_id=1, title='Synthetic safety event', dedup_ref_key='same-event')
    assert first['errors'] == []
    assert attempts == 1
    await notify_async(delivery_db, 'patient_alert', patient_id=1,
                       doctor_user_id=1, title='Synthetic safety event', dedup_ref_key='same-event')
    with SessionLocal() as admin:
        assert admin.execute(text('SELECT count(*) FROM notifications WHERE user_id=1')).scalar() == 1


def test_dedup_return_restores_actor_inside_the_existing_transaction(delivery_db):
    """Independent challenge F5: cover restoration without transaction end."""
    notify(delivery_db, 'plan_pending_approval', patient_id=1, doctor_user_id=1, title='Doctor notice')
    set_current_user(3)
    delivery_db.rollback()
    result = notify(delivery_db, 'plan_pending_approval', patient_id=1, doctor_user_id=1, title='Duplicate')
    assert result['channels_attempted'] == ['dedup_suppressed']
    assert not delivery_db.in_transaction()
    assert delivery_db.execute(text("SELECT current_setting('app.user_id', true)")).scalar() == '3'
    assert get_current_user() == 3


def test_notification_sql_failure_preserves_caller_transaction(delivery_db):
    """F2 with a real SQL error and declared caller commit ownership."""
    from app.models.notification import Notification
    set_current_user(1)
    delivery_db.rollback()
    notify(delivery_db, 'plan_pending_approval', patient_id=1, doctor_user_id=1, title='Doctor notice')
    own = delivery_db.query(Notification).one()
    own.body = 'Caller edit survives recipient SQL failure'
    with engine.begin() as conn:
        conn.execute(text("""CREATE FUNCTION audit_reject_patient_notice() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN IF NEW.user_id=3 THEN RAISE EXCEPTION 'injected recipient rejection' USING ERRCODE='42501';
        END IF; RETURN NEW; END $$"""))
        conn.execute(text('CREATE TRIGGER audit_reject_patient_notice BEFORE INSERT ON notifications '
                          'FOR EACH ROW EXECUTE FUNCTION audit_reject_patient_notice()'))
    try:
        result = notify(delivery_db, 'plan_delivered', own_transaction=False,
                        patient_id=1, title='Patient notice')
        assert result['errors']
        assert result['channels_succeeded'] == []
        assert get_current_user() == 1
        assert delivery_db.execute(text("SELECT current_setting('app.user_id', true)")).scalar() == '1'
        delivery_db.commit()
        with SessionLocal() as admin:
            assert admin.execute(text('SELECT body FROM notifications WHERE user_id=1')).scalar() == own.body
            assert admin.execute(text('SELECT count(*) FROM notifications WHERE user_id=3')).scalar() == 0
    finally:
        delivery_db.rollback()
        with engine.begin() as conn:
            conn.execute(text('DROP TRIGGER audit_reject_patient_notice ON notifications'))
            conn.execute(text('DROP FUNCTION audit_reject_patient_notice()'))


def test_caller_rollback_discards_notification_and_dedup_together(delivery_db):
    result = notify(delivery_db, 'plan_pending_approval', own_transaction=False,
                    patient_id=1, doctor_user_id=1, title='Uncommitted event', dedup_ref_key='rollback-job')
    assert result['errors'] == []
    assert result['channels_succeeded'] == []
    assert 'db_notification' in result['_pending_db_channels']
    with SessionLocal() as admin:
        assert admin.execute(text('SELECT count(*) FROM notifications')).scalar() == 0
    delivery_db.rollback()
    recovered = notify(delivery_db, 'plan_pending_approval', patient_id=1, doctor_user_id=1,
                       title='Recovered event', dedup_ref_key='rollback-job')
    assert recovered['errors'] == []
    assert 'dedup_suppressed' not in recovered['channels_attempted']
    with SessionLocal() as admin:
        assert admin.execute(text('SELECT count(*) FROM notifications')).scalar() == 1
        assert admin.execute(text('SELECT count(*) FROM notification_dedup_keys')).scalar() == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('escalated', [False, True])
async def test_job_completion_already_contains_durable_notification_intent(delivery_db, escalated):
    """Simulate process exit immediately after its terminal commit; no worker callback."""
    from app.models.plan_generation_job import PlanGenerationJob
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
    job_id = 'atomic-completion-replay'
    with SessionLocal() as admin:
        admin.add(PlanGenerationJob(id=job_id, doctor_id=1, clinic_id=1, patient_id=1,
                                   status='running', worker_id='synthetic-owner', request_payload={}, request_hash='atomic'))
        admin.commit()
    result = {'plan_metadata': {'patient_id': '1', 'patient_name': 'Synthetic 3'},
              '__meta': {'escalation_level': 'escalated' if escalated else 'routine',
                         'escalation_reasons': [{'code': 'review_requested'}] if escalated else []}}
    won = await SqlJobRepo(delivery_db).mark_succeeded(job_id=job_id, worker_id='synthetic-owner', result=result)
    assert won
    with SessionLocal() as admin:
        assert admin.execute(text('SELECT status FROM plan_generation_jobs WHERE id=:id'), {'id': job_id}).scalar() == 'succeeded'
        notices = admin.execute(text('SELECT notification_type FROM notifications WHERE user_id=1')).scalars().all()
        # S3: ONE notice per job, the strongest that applies. An escalated job is
        # announced once as plan_requires_review (critical: pushed at once, not
        # digested); a routine one as plan_pending_approval (high: digested).
        assert notices == (['plan_requires_review'] if escalated else ['plan_pending_approval'])
        assert admin.execute(text('SELECT count(*) FROM notification_coalesce_queue WHERE user_id=1')).scalar() == (0 if escalated else 1)
    assert get_current_user() is None


@pytest.mark.asyncio
async def test_notification_sql_failure_after_generation_recovers_without_rerunning_job(delivery_db):
    from app.models.plan_generation_job import PlanGenerationJob
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
    from app.services.generation_notifications import reconcile_completion_notices, NOTICE_ACK
    with SessionLocal() as admin:
        admin.add(PlanGenerationJob(id='recover-notice', doctor_id=1, clinic_id=1, patient_id=1,
                                   status='running', worker_id='owner', request_payload={}, request_hash='recover'))
        admin.commit()
    with engine.begin() as conn:
        conn.execute(text("""CREATE FUNCTION audit_notice_outage() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'injected delivery outage' USING ERRCODE='42501'; END $$"""))
        conn.execute(text('CREATE TRIGGER audit_notice_outage BEFORE INSERT ON notifications '
                          'FOR EACH ROW EXECUTE FUNCTION audit_notice_outage()'))
    try:
        won = await SqlJobRepo(delivery_db).mark_succeeded(job_id='recover-notice', worker_id='owner', result={
            'plan_metadata': {'patient_name': 'Synthetic 3'},
            '__meta': {'escalation_level': 'escalated', 'escalation_reasons': [{'code': 'review_requested'}]},
        })
        assert won
        with SessionLocal() as admin:
            assert admin.execute(text("SELECT status FROM plan_generation_jobs WHERE id='recover-notice'")).scalar() == 'succeeded'
            assert admin.execute(text('SELECT count(*) FROM notifications')).scalar() == 0
            assert admin.execute(text('SELECT count(*) FROM plan_generation_events WHERE event_type=:ack'), {'ack': NOTICE_ACK}).scalar() == 0
    finally:
        delivery_db.rollback()
        with engine.begin() as conn:
            conn.execute(text('DROP TRIGGER audit_notice_outage ON notifications'))
            conn.execute(text('DROP FUNCTION audit_notice_outage()'))
    # Fresh sessions model a new worker process. No generation function or
    # provider is called: recovery reads the already persisted result.
    first = reconcile_completion_notices(delivery_db.get_bind())
    assert first == {'recovered': 1, 'deferred': 0}
    assert reconcile_completion_notices(delivery_db.get_bind()) == {'recovered': 0, 'deferred': 0}
    with SessionLocal() as admin:
        # S3: the recovered escalated job is one notice, not a pair.
        assert admin.execute(text('SELECT count(*) FROM notifications')).scalar() == 1
        assert admin.execute(text('SELECT count(*) FROM plan_generation_events WHERE event_type=:ack'), {'ack': NOTICE_ACK}).scalar() == 1
        assert admin.execute(text('SELECT count(*) FROM plan_generation_calls')).scalar() == 0
    assert get_current_user() is None


@pytest.mark.asyncio
async def test_displaced_worker_cannot_queue_completion_notice(delivery_db):
    from app.models.plan_generation_job import PlanGenerationJob
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
    with SessionLocal() as admin:
        admin.add(PlanGenerationJob(id='fenced-notice', doctor_id=1, clinic_id=1, patient_id=1,
                                   status='running', worker_id='winner', request_payload={}, request_hash='fence'))
        admin.commit()
    assert not await SqlJobRepo(delivery_db).mark_succeeded(job_id='fenced-notice', worker_id='loser', result={})
    with SessionLocal() as admin:
        assert admin.execute(text('SELECT count(*) FROM notifications')).scalar() == 0
        assert admin.execute(text('SELECT count(*) FROM plan_generation_events')).scalar() == 0


@pytest.mark.asyncio
async def test_committed_push_intent_recovers_after_exit_and_is_not_sent_twice(delivery_db, monkeypatch):
    from app.models.notification import NotificationPreference
    from app.services.notification_router import UnifiedNotificationRouter, NotificationEvent
    from app.services.notification_push_delivery import deliver_prepared_pushes, due_push_filter
    from app.services.notification_service import NotificationService, PushOutcome
    from datetime import datetime, timezone
    from app.models.notification import Notification
    with SessionLocal() as admin:
        admin.add(NotificationPreference(user_id=1, push_enabled=True, push_token='synthetic-token'))
        admin.commit()
    calls = []
    # `preview` is the redacted lock-screen pair added with the H[7] fix; this
    # double stands in for the real _deliver and has to carry its signature.
    async def accepted(self, prefs, title, body, data=None, preview=None):
        calls.append(data)
        # A different DB session already sees both the row and its receipt.
        with SessionLocal() as admin:
            assert admin.execute(text('SELECT count(*) FROM notifications')).scalar() == 1
            assert admin.execute(text('SELECT count(*) FROM notification_dedup_keys')).scalar() == 1
        return PushOutcome(True, 'fcm')
    monkeypatch.setattr(NotificationService, '_deliver', accepted)
    staged = UnifiedNotificationRouter(delivery_db).stage(
        NotificationEvent('patient_alert', doctor_user_id=1, patient_id=1,
                          title='Synthetic notice', dedup_ref_key='push-restart'), prepare_push=True)
    assert not staged['errors']
    assert calls == []
    delivery_db.commit()  # process exits before any immediate dispatch
    identities = staged['_push_notifications']
    assert len(identities) == 1
    first = await deliver_prepared_pushes(delivery_db.get_bind(), identities)
    assert first == {'channels_succeeded': ['push'], 'errors': []}
    assert await deliver_prepared_pushes(delivery_db.get_bind(), identities) == {'channels_succeeded': [], 'errors': []}
    assert len(calls) == 1
    with SessionLocal() as admin:
        assert admin.query(Notification).filter(due_push_filter(datetime.now(timezone.utc))).count() == 0
        assert admin.execute(text('SELECT delivery_state FROM notifications')).scalar() == 'sent'


def test_coalesce_and_digest_rows_are_not_individual_push_intents(delivery_db):
    from datetime import datetime, timezone
    from app.models.notification import Notification
    from app.services.notification_push_delivery import due_push_filter
    for event_type in ('plan_pending_approval', 'finance_share_earned'):
        notify(delivery_db, event_type, patient_id=1, doctor_user_id=1, title='Deferred summary')
    with SessionLocal() as admin:
        assert admin.execute(text('SELECT count(*) FROM notifications')).scalar() == 2
        assert admin.query(Notification).filter(due_push_filter(datetime.now(timezone.utc))).count() == 0
        assert admin.execute(text('SELECT count(*) FROM notification_coalesce_queue')).scalar() == 1
        assert admin.execute(text('SELECT count(*) FROM notification_digest_queue')).scalar() == 1


def test_unlinked_case_does_not_retain_model_invented_identity(delivery_db):
    """Independent challenge F6: no authoritative patient means no model ID."""
    from types import SimpleNamespace
    from app.features.plan_generation.infrastructure.patient_identity import bind_plan_patient_identity
    plan = SimpleNamespace(plan_metadata=SimpleNamespace(patient_id='55', patient_name='Invented'))
    bind_plan_patient_identity(delivery_db, plan, patient_id=None, clinic_id=1)
    assert plan.plan_metadata.patient_id == ''
    assert plan.plan_metadata.patient_name == ''


def test_failed_caregiver_insert_keeps_valid_doctor_and_sibling(delivery_db):
    """A real PostgreSQL write denial, beyond merely filtering stale links."""
    from app.models.caregiver import CaregiverLink
    with SessionLocal() as admin:
        for user_id in (5, 6):
            admin.add(User(id=user_id, phone=f'+99899007000{user_id}',
                           full_name=f'Synthetic caregiver {user_id}', role='caregiver'))
            admin.flush()
            admin.add(CaregiverLink(patient_id=1, caregiver_user_id=user_id,
                                    relation_type='family', caregiver_name='Synthetic',
                                    is_active=True, can_receive_alerts=True))
        admin.commit()
    with engine.begin() as conn:
        conn.execute(text("""CREATE FUNCTION audit_reject_caregiver() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF EXISTS (SELECT 1 FROM caregiver_links WHERE id=NEW.caregiver_link_id AND caregiver_user_id=5) THEN
                RAISE EXCEPTION 'injected recipient rejection' USING ERRCODE='42501';
            END IF;
            RETURN NEW;
        END $$"""))
        conn.execute(text('CREATE TRIGGER audit_reject_caregiver BEFORE INSERT ON caregiver_alerts '
                          'FOR EACH ROW EXECUTE FUNCTION audit_reject_caregiver()'))
    try:
        result = notify(delivery_db, 'adherence_summary', patient_id=1, doctor_user_id=1,
                        title='Synthetic event with one denied sibling')
        assert result['errors']
        assert 'db_notification' in result['channels_succeeded']
        with SessionLocal() as admin:
            assert admin.execute(text('SELECT count(*) FROM notifications WHERE user_id=1')).scalar() == 1
            assert admin.execute(text('SELECT l.caregiver_user_id FROM caregiver_alerts a '
                                      'JOIN caregiver_links l ON l.id=a.caregiver_link_id')).scalars().all() == [6]
        assert get_current_user() is None
    finally:
        delivery_db.rollback()
        with engine.begin() as conn:
            conn.execute(text('DROP TRIGGER audit_reject_caregiver ON caregiver_alerts'))
            conn.execute(text('DROP FUNCTION audit_reject_caregiver()'))


@pytest.mark.parametrize('event_type', ['plan_pending_approval', 'patient_alert'])
def test_concurrent_same_event_is_admitted_once(delivery_db, event_type):
    """Two requests race before either delivery receipt exists."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from app.services.notification_router import UnifiedNotificationRouter, NotificationEvent
    import asyncio

    # Widen the actual SQL race, without changing the dedup query or service.
    with engine.begin() as conn:
        conn.execute(text("""CREATE FUNCTION audit_delay_notification() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN PERFORM pg_sleep(0.35); RETURN NEW; END $$"""))
        conn.execute(text('CREATE TRIGGER audit_delay_notification BEFORE INSERT ON notifications '
                          'FOR EACH ROW EXECUTE FUNCTION audit_delay_notification()'))
    barrier = Barrier(2)
    factory = sessionmaker(bind=delivery_db.get_bind(), expire_on_commit=False)
    install_rls_session_listener(factory)

    def submit():
        clinic = set_current_clinic(1)
        actor = set_current_user(None)
        try:
            with factory() as db:
                barrier.wait(timeout=10)
                router = UnifiedNotificationRouter(db)
                event = NotificationEvent(event_type, patient_id=1, doctor_user_id=1,
                                          title='Concurrent synthetic notice', dedup_ref_key='same-job')
                result = (asyncio.run(router.route(event)) if event_type == 'patient_alert'
                          else router.route_sync(event))
                # The suppressed-count update is owned by the caller on early return.
                db.commit()
                return result
        finally:
            reset_current_user(actor)
            reset_current_clinic(clinic)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: submit(), range(2)))
        assert all(not result['errors'] for result in results), results
        assert sum('db_notification' in result['channels_succeeded'] for result in results) == 1
        assert sum('dedup_suppressed' in result['channels_attempted'] for result in results) == 1
        with SessionLocal() as admin:
            assert admin.execute(text('SELECT count(*) FROM notifications WHERE user_id=1')).scalar() == 1
            assert admin.execute(text('SELECT count(*) FROM notification_dedup_keys WHERE user_id=1')).scalar() == 1
    finally:
        delivery_db.rollback()
        with engine.begin() as conn:
            conn.execute(text('DROP TRIGGER audit_delay_notification ON notifications'))
            conn.execute(text('DROP FUNCTION audit_delay_notification()'))


@pytest.mark.asyncio
@pytest.mark.parametrize('escalated', [False, True])
async def test_completion_notices_store_no_patient_name(delivery_db, escalated):
    """DC-2: the patient's name is encrypted on users; a completion notice wrote it
    in plaintext into notifications.title/body/template_params and into the coalesce
    queue's title/body/metadata. A notice is structural: it names the job and the
    patient id, and the reader's own authorised view supplies the patient."""
    from app.models.plan_generation_job import PlanGenerationJob
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
    job_id = 'no-name-in-notice'
    with SessionLocal() as admin:
        admin.add(PlanGenerationJob(id=job_id, doctor_id=1, clinic_id=1, patient_id=1,
                                   status='running', worker_id='synthetic-owner', request_payload={}, request_hash='noname'))
        admin.commit()
    result = {'plan_metadata': {'patient_id': '1', 'patient_name': 'Synthetic Plaintextname'},
              '__meta': {'escalation_level': 'escalated' if escalated else 'routine',
                         'escalation_reasons': [{'code': 'review_requested'}] if escalated else []}}
    assert await SqlJobRepo(delivery_db).mark_succeeded(job_id=job_id, worker_id='synthetic-owner', result=result)
    with SessionLocal() as admin:
        stored = admin.execute(text(
            "SELECT title || ' ' || body || ' ' || coalesce(template_params::text, '') FROM notifications "
            "UNION ALL SELECT title || ' ' || body || ' ' || coalesce(metadata_json::text, '') "
            "FROM notification_coalesce_queue")).scalars().all()
    # S3: one notice per job; a routine (high) one is also in the digest queue.
    assert len(stored) == (1 if escalated else 2)
    for row in stored:
        assert 'Plaintextname' not in row, row
