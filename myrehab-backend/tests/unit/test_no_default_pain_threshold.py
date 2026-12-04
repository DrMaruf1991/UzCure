from app.api.endpoints.plan_exercises import ExerciseCreate
from app.models.daily_task import DailyTask
from app.models.plan_exercise import PlanExercise
from app.schemas.tasks import DailyTaskOut, PlanExerciseOut


def test_creation_contracts_do_not_invent_pain_threshold():
    # S9: the dose is stated (no default), and still no pain threshold is invented.
    request = ExerciseCreate(exercise_name="Registry exercise", sets=2, reps=8, frequency="daily")

    assert request.stop_if_pain_exceeds is None
    assert PlanExercise.stop_if_pain_exceeds.default is None
    assert DailyTask.stop_if_pain_exceeds.default is None


def test_response_contracts_preserve_missing_threshold():
    assert PlanExerciseOut.model_fields["stop_if_pain_exceeds"].default is None
    assert DailyTaskOut.model_fields["stop_if_pain_exceeds"].default is None
