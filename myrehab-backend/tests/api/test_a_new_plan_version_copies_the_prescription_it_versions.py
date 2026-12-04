"""A new plan version copies the prescription it versions; it never invents or drops one.

O3 (integrity 2026-10-09). `POST /api/plan-approval/create-version/{plan_id}`
copied each active exercise by hand: `sets ... or 3`, `reps ... or 10`,
`frequency ... or "daily"`, so an exercise whose dose was never set (a dose the
generator withheld, NULL) became "3 x 10, daily" in the new version, and the
hand-written list omitted phase_number, clinic_id, safety_level,
contraindications, evidence and media identity, so a recorded contraindication
vanished from the version the doctor goes on to edit and approve. The MDT
amendment path had its own complete copy. One copy now serves both, derived from
the model's own columns, so a column added later cannot be silently dropped.
"""

from __future__ import annotations

from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.endpoints import plan_approval
from app.models.doctor_patient import DoctorPatient
from app.models.plan_exercise import PlanExercise
from app.models.rehab_plan import RehabPlan
from tests.api.test_doctor_plans import _FakeDB, _make_assignment, _make_plan, _make_user

# What a version legitimately does not carry over: its own identity and clock.
_VERSION_OWN = {"id", "plan_id", "created_at", "updated_at"}


def _source_row() -> PlanExercise:
    return PlanExercise(
        plan_id=1, clinic_id=1, phase_number=2, exercise_id="EX1", exercise_name="Exercise",
        sets=None, reps=None, hold_seconds=None, duration_minutes=None, frequency=None, days_per_week=None,
        safety_level="high", contraindications="recorded contraindication", precautions="recorded precaution",
        evidence_source="registry", evidence_level="B", body_region="KNEE", sort_order=3, is_active=True,
        min_sets=None, max_sets=None,
    )


def _version(rows):
    db = _FakeDB()
    original = _make_plan(id=1, status="approved", is_approved=True, clinic_id=1)
    original.create_new_version = lambda doctor_id: _make_plan(
        id=None, status="draft", is_approved=False, clinic_id=1,
        patient_id=original.patient_id, doctor_id=doctor_id,
    )
    db.set_result(RehabPlan, original)
    db.set_result(DoctorPatient, _make_assignment())
    db.set_result(PlanExercise, rows)
    plan_approval.create_new_version(plan_id=1, db=db, current_user=_make_user(), clinic_id=1)
    return [obj for obj in db.added if isinstance(obj, PlanExercise)]


def _columns() -> list[str]:
    return [attr.key for attr in inspect(PlanExercise).column_attrs]


def test_an_unset_dose_stays_unset_in_the_new_version():
    (copy,) = _version([_source_row()])
    assert (copy.sets, copy.reps, copy.frequency) == (None, None, None)


def test_every_clinical_column_of_the_exercise_reaches_the_new_version():
    source = _source_row()
    (copy,) = _version([source])
    differs = {
        key: (getattr(source, key), getattr(copy, key))
        for key in _columns()
        if key not in _VERSION_OWN and getattr(source, key) != getattr(copy, key)
    }
    assert differs == {}


def test_an_unset_dose_is_stored_as_null_not_as_the_column_default():
    """The ORM default (sets=3, reps=10, "daily") applies only to an omitted value.

    The copy passes every column explicitly, so a NULL dose reaches the row as
    NULL. Proven on a real flush, not on the Python object.
    """
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    from tests.fixture_schema import create_tables

    create_tables(engine, [PlanExercise.__table__])
    session = sessionmaker(bind=engine)()
    from app.services.plan_exercise_copy import copied_plan_exercise

    from sqlalchemy import event

    inserts = []

    @event.listens_for(engine, "before_cursor_execute")
    def _capture(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("INSERT INTO PLAN_EXERCISES"):
            inserts.append((statement, parameters))

    session.add(copied_plan_exercise(_source_row(), to_plan_id=7))
    session.commit()
    # The dose columns are IN the INSERT with NULL, so no database server
    # default (the live schema has sets DEFAULT 3, reps DEFAULT 10) can fill them.
    (statement, parameters), = inserts
    columns = [c.strip() for c in statement.split("(", 1)[1].split(")", 1)[0].split(",")]
    for name in ("sets", "reps", "frequency"):
        assert name in columns and parameters[columns.index(name)] is None, name
    stored = session.query(PlanExercise.sets, PlanExercise.reps, PlanExercise.frequency).one()
    assert tuple(stored) == (None, None, None)
