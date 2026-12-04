"""Two real PostgreSQL transactions: approval and legacy row mutation serialize."""
# ruff: noqa: F401,F811
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import pytest
from fastapi import HTTPException
from sqlalchemy import event
from app.db.database import SessionLocal, engine
from app.api.endpoints import plan_exercises as api
from app.models.rehab_plan import RehabPlan
from app.models.plan_exercise import PlanExercise
from tests.features.plan_generation.api.test_approval import _seed_fk_targets, db_session

pytestmark = pytest.mark.skipif('sqlite' in os.environ.get('DATABASE_URL','sqlite:///'), reason='Dedicated PostgreSQL required')


def test_approval_lock_wins_over_waiting_manual_edit(_seed_fk_targets, db_session):
    plan=RehabPlan(clinic_id=1, patient_id=1, doctor_id=7, status='draft',
        diagnosis='Synthetic lock fixture',plan_text='Synthetic fixture')
    db_session.add(plan); db_session.flush()
    exercise=PlanExercise(plan_id=plan.id,clinic_id=1,exercise_id='fixture_movement_001',exercise_name='Before')
    db_session.add(exercise); db_session.commit()
    pid,eid=plan.id,exercise.id
    reached=threading.Event()
    def before_execute(conn,cursor,statement,params,context,many):
        if threading.current_thread().name.startswith('legacy-edit') and 'FOR UPDATE' in statement and 'rehab_plans' in statement:
            reached.set()
    event.listen(engine,'before_cursor_execute',before_execute)
    try:
        with SessionLocal() as approval:
            locked=approval.query(RehabPlan).filter(RehabPlan.id==pid).with_for_update().one()
            locked.status='approved'
            approval.flush()
            def edit():
                with SessionLocal() as other:
                    try:
                        api.update_exercise(eid,api.ExerciseCreate(exercise_name='After',sets=2,reps=8,frequency='daily'),current_user=SimpleNamespace(id=7,role='doctor'),db=other,clinic_id=1)
                    except HTTPException as exc:
                        return exc.status_code
                    return 200
            with ThreadPoolExecutor(max_workers=1,thread_name_prefix='legacy-edit') as pool:
                future=pool.submit(edit)
                # A request the endpoint refuses before it reaches the plan lock (S9: a dose is
                # required) must fail as itself, not as a lock that never came.
                assert reached.wait(3), future.exception(timeout=0) if future.done() else 'plan lock not reached'
                assert not future.done()
                approval.commit()
                assert future.result(timeout=3)==409
        db_session.expire_all()
        assert db_session.get(PlanExercise,eid).exercise_name=='Before'
        assert db_session.get(RehabPlan,pid).is_approved
    finally:
        event.remove(engine,'before_cursor_execute',before_execute)
