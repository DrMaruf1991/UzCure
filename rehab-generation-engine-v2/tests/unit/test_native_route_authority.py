from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from types import SimpleNamespace
from app.db import database
from app.db.rls_session import is_web_session, set_web_scope, reset_web_scope, set_current_user, reset_current_user
from app.features.plan_generation.api import media_routes as routes
from tests.unit.test_confirmed_plan_media import db as db_fixture, preview, SCOPE
from tests.unit.test_native_media_adoption import adoption_store as adoption_fixture, store as store_fixture, prepare

db = db_fixture
adoption_store = adoption_fixture
store = store_fixture


def test_fresh_native_stream_session_is_explicitly_web_scoped(monkeypatch):
    engine=create_engine('sqlite://')
    monkeypatch.setattr(database,'SessionLocal',sessionmaker(bind=engine))
    token=set_web_scope(False)
    try:
        with routes.native_authority_session() as session:
            assert is_web_session(session), 'Stream session must never become a background bypass session'
    finally:
        reset_web_scope(token)
        engine.dispose()


def test_current_case_owner_can_evaluate_exact_native_media_rights(adoption_store):
    session,repo,*_=adoption_store
    session.execute(text("UPDATE plan_generation_jobs SET patient_id=NULL WHERE id='job-1'"))
    session.commit()
    from app.features.plan_generation.domain.source_permissions import UsageContext
    ticket=prepare(adoption_store,context=UsageContext(clinic_id=1,job_id='job-1',plan_revision=0))
    session.execute(text("UPDATE plan_generation_jobs SET status='succeeded' WHERE id='job-1'"))
    session.commit()
    token=set_current_user(2)
    try:
        assert repo.evaluate_media_use(ticket.request).state=='allowed'
    finally:
        reset_current_user(token)


def test_inline_head_does_not_record_video_inspection(db):
    from app.models.plan_generation_media import PlanGenerationMedia
    value=preview(db)
    response=routes.read_content(db,job_id=SCOPE['job_id'],asset_id=value['asset_id'],
        user=SimpleNamespace(id=7,role='doctor'),clinic_id=1,range_header=None,head=True)
    assert response.body==b''
    db.expire_all()
    assert db.get(PlanGenerationMedia,value['asset_id']).previewed_at is None
