"""The only pain threshold the product acts on must actually exist.

`plan_exercises.stop_if_pain_exceeds` has eight readers -- `DailyTask.check_red_flags`,
`PlanSlicer.get_execution_hold`, `SafetyMonitor.check_exercise_safety` and the
patient's task card among them -- and on the AI path it had zero writers. Not
because the INSERT forgot it, but because there was nowhere for a value to come
from: it was absent from the `Exercise` entity AND from the LLM tool schema, so
the model could not author it and the server never filled it.

A patient on a generated plan reporting 9/10 pain was therefore not flagged, not
held, and not escalated. The safety machinery was intact and simply never
received an input.

The existing test for this area seeds `plan_exercises.stop_if_pain_exceeds`
directly and exercises only the delivery copier, so it passed while the source
column was never populated. These assert the authoring and persistence halves it
skips.
"""

from __future__ import annotations

import inspect

from app.features.plan_generation.domain.entities import Exercise
from app.features.plan_generation.infrastructure import plan_writer
from app.features.plan_generation.application.llm_functions import plan_tool_schema


def _exercise_schema() -> dict:
    s = plan_tool_schema()
    return s["properties"]["phases"]["items"]["properties"]["exercises"]["items"]


def test_the_model_can_author_a_pain_threshold():
    ex = _exercise_schema()
    assert ex.get("additionalProperties") is False, "premise: an absent slot is unreachable"
    assert "stop_if_pain_exceeds" in ex["properties"], (
        "the model cannot express a stop-if-pain limit, so the column stays NULL "
        "and every downstream pain check is inert"
    )


def test_the_threshold_is_optional_but_bounded():
    ex = _exercise_schema()
    assert "stop_if_pain_exceeds" not in ex.get("required", []), (
        "forcing a threshold on every exercise invites invented limits"
    )
    assert "null" in ex["properties"]["stop_if_pain_exceeds"]["type"]


def test_the_entity_carries_it_on_the_nrs_scale():
    field = Exercise.model_fields["stop_if_pain_exceeds"]
    assert field.default is None
    parsed = Exercise.model_validate(
        {"name": "Knee extension", "stop_if_pain_exceeds": 4}
    )
    assert parsed.stop_if_pain_exceeds == 4

    import pytest

    with pytest.raises(Exception):
        Exercise.model_validate({"name": "x", "stop_if_pain_exceeds": 11})


def test_the_delivery_writer_persists_it():
    """Asserted on the SQL literal: the surrounding comment names the column."""
    src = inspect.getsource(plan_writer)
    start = src.index("INSERT INTO plan_exercises")
    sql = src[start : src.index('"""', start)]

    cols, values = sql.split("VALUES", 1)
    assert "stop_if_pain_exceeds" in cols, "the column is not written"
    assert ":stop_if_pain_exceeds" in values, "the column is declared but not bound"


def test_the_task_the_patient_executes_still_receives_it():
    """The copier was always correct; it was copying NULL."""
    src = inspect.getsource(plan_writer)
    start = src.index("INSERT INTO daily_tasks")
    sql = src[start : src.index('"""', start)]
    assert "stop_if_pain_exceeds" in sql
