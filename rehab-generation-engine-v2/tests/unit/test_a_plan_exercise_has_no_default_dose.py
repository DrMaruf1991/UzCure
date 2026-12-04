"""O3 (2026-10-09): a plan exercise carries no dose nobody prescribed.

`Column(default=3)` / `default=10` / `default="daily"` fired for an unset AND
for an explicit None, so any ORM writer that carried no dose (a version copy,
an MDT amendment) stored "3 x 10, daily". The INSERT the ORM sends must name
the dose columns with NULL: PostgreSQL's own column defaults (v051/v700) fire
only for a column an INSERT omits, so naming them NULL is what keeps the
database from supplying the dose instead.
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app.models.plan_exercise import PlanExercise

DOSE = ("sets", "reps", "frequency")


def _inserted(**dose):
    engine = create_engine("sqlite://")
    from tests.fixture_schema import create_tables

    create_tables(engine, [PlanExercise.__table__])
    seen: list[tuple[str, tuple]] = []

    @event.listens_for(engine, "before_cursor_execute")
    def _capture(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("INSERT INTO PLAN_EXERCISES"):
            seen.append((statement, tuple(parameters)))

    with Session(engine) as session:
        row = PlanExercise(plan_id=1, exercise_name="Knee extension", exercise_id="EX-001", **dose)
        session.add(row)
        session.flush()
        stored = {name: getattr(row, name) for name in DOSE}
        session.rollback()
    assert len(seen) == 1
    statement, parameters = seen[0]
    columns = [part.strip() for part in statement.split("(", 1)[1].split(")", 1)[0].split(",")]
    return stored, dict(zip(columns, parameters))


@pytest.mark.parametrize("dose", [{}, {"sets": None, "reps": None, "frequency": None}],
                         ids=["unset", "explicit-none"])
def test_an_unprescribed_dose_is_stored_null_and_named_in_the_insert(dose):
    stored, sent = _inserted(**dose)
    assert stored == {"sets": None, "reps": None, "frequency": None}
    for name in DOSE:
        # Named in the INSERT (so no database default can fire) and NULL.
        assert name in sent and sent[name] is None, (name, sent)


def test_a_prescribed_dose_is_stored_exactly():
    stored, sent = _inserted(sets=2, reps=8, frequency="3 times a week")
    assert stored == {"sets": 2, "reps": 8, "frequency": "3 times a week"}
    assert (sent["sets"], sent["reps"], sent["frequency"]) == (2, 8, "3 times a week")


def test_the_model_declares_no_dose_default():
    for name in DOSE:
        column = PlanExercise.__table__.c[name]
        assert column.default is None and column.server_default is None, name
        assert column.nullable, name
