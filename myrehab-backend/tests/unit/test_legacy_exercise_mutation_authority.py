"""Real disposable ORM persistence tests for the legacy materialized-row routes."""
from types import SimpleNamespace as S
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app.api.endpoints import plan_exercises as api
from app.models.rehab_plan import RehabPlan
from app.models.plan_exercise import PlanExercise
from app.models.doctor_patient import DoctorPatient
from app.models.doctor_patient_assignment_event import DoctorPatientAssignmentEvent
from app.models.plan_generation_job import PlanGenerationJob
from app.models.ai_audit_log import AIAuditLog
from tests.fixture_schema import create_tables

class IsolatedSession(Session):
    def query(self, *entities, **kwargs):
        return super().query(*entities, **kwargs).enable_eagerloads(False)

@pytest.fixture
def db(tmp_path):
    engine = create_engine('sqlite:///' + str(tmp_path / 'legacy.db'))
    # DoctorPatient selectin-loads its assignment history (doctor_patient.py), as production maps it.
    for model in (RehabPlan, PlanExercise, DoctorPatient, DoctorPatientAssignmentEvent, PlanGenerationJob, AIAuditLog):
        create_tables(engine, model)
    with IsolatedSession(engine) as session:
        session.add(RehabPlan(id=20, clinic_id=3, patient_id=4, doctor_id=7,
            status='draft', is_approved=False, diagnosis='Synthetic fixture', plan_text='Synthetic plan fixture'))
        # The treating doctor: plan routes admit only the doctor who holds the
        # patient now (plan_exercises.verify_doctor_access -> doctor_holds_plan),
        # checked before the plan's state, as production does.
        session.add(DoctorPatient(doctor_id=7, patient_id=4, clinic_id=3, status="active"))
        session.add(PlanExercise(id=30, plan_id=20, clinic_id=3, exercise_id='fixture_movement_001',
            exercise_name='Fixture movement', video_url=None, sort_order=100, phase_number=1))
        session.commit()
        yield session
    engine.dispose()

def invoke(db, operation, user=None, clinic_id=3, **changes):
    user = user or S(id=7, role='doctor')
    args = dict(current_user=user, db=db, clinic_id=clinic_id)
    # S9: a manual exercise states its whole dose (no 3 x 10 "daily" default).
    payload = dict(exercise_name='Changed fixture', sets=2, reps=4, frequency='daily', **changes)
    if operation == 'create': return api.add_exercise_to_plan(20, api.ExerciseCreate(**payload), **args)
    if operation == 'update': return api.update_exercise(30, api.ExerciseCreate(**payload), **args)
    if operation == 'video': return api.bind_video_to_exercise(30, changes.get('video_url', 'https://fixture.example/demo.mp4'), **args)
    if operation == 'delete': return api.delete_exercise(30, hard_delete=False, **args)
    if operation == 'reorder': return api.reorder_exercise(30, new_order=999, **args)
    raise AssertionError(operation)

@pytest.mark.parametrize('operation', ['create','update','video','delete','reorder'])
@pytest.mark.parametrize('kind', ['approved','generated','imported','linked_job','superseded'])
def test_materialized_authority_cannot_be_bypassed(db, operation, kind):
    plan = db.get(RehabPlan, 20)
    if kind == 'approved': plan.status = 'approved'
    if kind == 'superseded': plan.is_current_version = False
    if kind == 'generated': plan.ai_provider = 'fixture-provider'
    if kind == 'imported': plan.ai_raw_response = {'phases': [{'exercises': []}]}
    if kind == 'linked_job':
        db.add(PlanGenerationJob(id='fixture-job',doctor_id=7,clinic_id=3,patient_id=4,
            plan_id=20,status='approved',request_hash='fixture',request_payload={}))
    db.commit()
    with pytest.raises(HTTPException) as error:
        invoke(db, operation)
    assert error.value.status_code == 409
    db.expire_all()
    ex = db.get(PlanExercise,30)
    assert ex.exercise_name == 'Fixture movement' and ex.video_url is None
    assert ex.is_active and ex.sort_order == 100
    assert db.query(PlanExercise).count() == 1

@pytest.mark.parametrize('operation', ['create','update','video'])
def test_manual_draft_cannot_introduce_video_without_preview_confirmation(db, operation):
    with pytest.raises(HTTPException) as error:
        invoke(db, operation, video_url='https://fixture.example/unconfirmed.mp4', video_source='registry')
    assert error.value.status_code == 409
    assert db.get(PlanExercise,30).video_url is None

@pytest.mark.parametrize('operation', ['create','update','video','delete','reorder'])
@pytest.mark.parametrize('role', ['nurse','caregiver','patient','admin'])
def test_writing_exercise_requires_doctor_role(db, operation, role):
    with pytest.raises(HTTPException) as error:
        invoke(db,operation,user=S(id=7,role=role))
    assert error.value.status_code == 403

@pytest.mark.parametrize('operation', ['create','update','video','delete','reorder'])
def test_tenant_and_assignment_guards_precede_mutation(db,operation):
    for kwargs, code in [({'clinic_id':99},404),({'user':S(id=99,role='doctor')},403)]:
        with pytest.raises(HTTPException) as error:
            invoke(db,operation,**kwargs)
        assert error.value.status_code == code
    assert db.get(PlanExercise,30).exercise_name == 'Fixture movement'


@pytest.mark.parametrize('operation', ['create','update','delete','reorder'])
def test_manual_unapproved_draft_remains_editable_without_new_media(db,operation):
    invoke(db,operation)
    db.expire_all()
    if operation == 'create':
        row = db.query(PlanExercise).filter(PlanExercise.id != 30).one()
        assert row.clinic_id == 3 and row.video_url is None and row.video_source is None
    elif operation == 'update': assert db.get(PlanExercise,30).exercise_name == 'Changed fixture'
    elif operation == 'delete': assert not db.get(PlanExercise,30).is_active
    else: assert db.get(PlanExercise,30).sort_order == 999
    assert db.query(AIAuditLog).count() == 1

@pytest.mark.parametrize('clear', [True,False])
def test_manual_existing_media_can_be_cleared_or_carried_but_never_relabelled(db,clear):
    row = db.get(PlanExercise,30)
    row.video_url='https://fixture.example/existing.mp4'
    row.video_source='doctor_added'
    db.commit()
    invoke(db,'update',video_url=None if clear else row.video_url, video_source=None if clear else row.video_source)
    db.expire_all()
    row=db.get(PlanExercise,30)
    assert row.video_url == (None if clear else 'https://fixture.example/existing.mp4')
    assert row.video_source == (None if clear else 'doctor_added')
    if not clear:
        with pytest.raises(HTTPException):
            invoke(db,'update',video_url=row.video_url,video_source='registry')

@pytest.mark.parametrize('operation', ['create','update','delete','reorder'])
def test_stale_identity_map_cannot_write_after_concurrent_approval(db,operation):
    stale=db.get(RehabPlan,20)
    assert not stale.is_approved
    with IsolatedSession(db.bind) as other:
        other.get(RehabPlan,20).status='approved'
        other.commit()
    assert not stale.is_approved
    with pytest.raises(HTTPException) as error:
        invoke(db,operation)
    assert error.value.status_code == 409
    assert stale.is_approved
    assert db.get(PlanExercise,30).exercise_name == 'Fixture movement'

def test_writing_guard_emits_fresh_row_lock(db):
    from sqlalchemy import event
    from sqlalchemy.dialects import postgresql
    statements=[]
    def capture(state):
        if getattr(state.statement,'_for_update_arg',None) is not None:
            statements.append(str(state.statement.compile(dialect=postgresql.dialect())))
    event.listen(db, 'do_orm_execute',capture)
    invoke(db,'update')
    assert any('rehab_plans' in sql and 'FOR UPDATE' in sql for sql in statements)

@pytest.mark.parametrize('language', ['en','ru','uz','uz-cyrl'])
def test_refusal_has_actionable_localized_copy(language):
    from app.core.messages import get_message, MessageKey
    for key in (MessageKey.PLAN_VERSION_REVIEW_REQUIRED,MessageKey.VIDEO_PREVIEW_CONFIRM_REQUIRED):
        text=get_message(key,language)
        assert len(text) > 50
        if language != 'en': assert text != get_message(key,'en')
