from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

from app.api.endpoints import patient_exercises, today_tasks
from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter


class _Result:
    def __init__(self, *, first=None, rows=None):
        self._first = first
        self._rows = rows or []

    def first(self):
        return self._first

    def fetchall(self):
        return self._rows


class _MaterializeDB:
    def __init__(self, duration, exercises):
        self.duration = duration
        self.exercises = exercises
        self.daily_task_params = []

    def execute(self, statement, params):
        sql = str(statement)
        if "SELECT expected_duration_days" in sql:
            return _Result(first=(self.duration,) if self.duration is not None else None)
        if "SELECT id, exercise_name" in sql:
            return _Result(rows=self.exercises)
        if "INSERT INTO daily_tasks" in sql:
            self.daily_task_params.append(dict(params))
            return _Result()
        raise AssertionError(sql)


def test_materialization_preserves_missing_sets_and_reps_as_null():
    db = _MaterializeDB(
        duration=1,
        # The delivery SELECT also carries the approved safety detail the
        # patient's Today screen reads off the task row: hold seconds,
        # precautions and the pain stop-rule.
        # 11 columns: the SELECT now also reads `exercise_description`, so the
        # patient's first 28 days carry the movement instruction instead of an
        # exercise name and nothing else.
        exercises=[
            (7, "Duration exercise", None, None, 12, 7, "daily", None, None, None,
             None, None)
        ],
    )

    count = SqlPlanWriter(db)._materialize_phase1_tasks_from_db(
        plan_id=3,
        patient_id=4,
        clinic_id=5,
        anchor=date(2026, 8, 26),
        now=datetime(2026, 8, 26, tzinfo=timezone.utc),
    )

    assert count == 1
    assert db.daily_task_params[0]["sets"] is None
    assert db.daily_task_params[0]["reps"] is None
    assert db.daily_task_params[0]["duration"] == 12


def test_materialization_fails_closed_when_phase_duration_is_missing():
    db = _MaterializeDB(duration=None, exercises=[])

    with pytest.raises(ValueError, match="phase 1 duration is required"):
        SqlPlanWriter(db)._materialize_phase1_tasks_from_db(
            plan_id=3,
            patient_id=4,
            clinic_id=5,
            anchor=date(2026, 8, 26),
            now=datetime(2026, 8, 26, tzinfo=timezone.utc),
        )

    assert db.daily_task_params == []


def test_registry_resolution_uses_plan_exercise_id_not_localized_name(monkeypatch):
    task = SimpleNamespace(plan_exercise_id=11, exercise_name="Товонни сирпантириш")
    plan_exercise = SimpleNamespace(id=11, exercise_id="msk_knee_001")
    registry = SimpleNamespace(exercise_id="msk_knee_001", canonical_name="Heel slides")
    seen_models = []

    class _Query:
        def __init__(self, rows):
            self.rows = rows

        def filter(self, *_args):
            return self

        def all(self):
            return self.rows

    class _DB:
        def query(self, model):
            seen_models.append(model)
            if model is patient_exercises.PlanExercise:
                return _Query([plan_exercise])
            if model is patient_exercises.ExerciseLibrary:
                return _Query([registry])
            raise AssertionError(model)

    rows = patient_exercises._registry_exercises_for_tasks(_DB(), [task])

    assert rows == {"msk_knee_001": registry}
    assert seen_models == [patient_exercises.PlanExercise, patient_exercises.ExerciseLibrary]


def test_uzbek_cyrillic_today_copy_and_dose_format_do_not_fall_back():
    exercise = SimpleNamespace(
        sets=2,
        reps=8,
        hold_seconds=None,
        duration_minutes=None,
    )

    assert "тўплам" in today_tasks.format_duration_or_reps(exercise, "uz-cyrl")
    assert "Бугунги машқ" in today_tasks._GREETINGS["uz-cyrl"]["morning"]


def test_patient_exercise_response_preserves_unknown_dose_as_null():
    item = patient_exercises.VideoExerciseItem(
        id=1,
        name="Машқ",
        sets=None,
        reps=None,
        duration_minutes=None,
        is_completed=False,
        status="pending",
        video_url=None,
        thumbnail_url=None,
        instructions=None,
        target_muscles=None,
    )

    assert item.sets is None
    assert item.reps is None
    assert item.duration_minutes is None
