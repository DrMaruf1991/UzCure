"""What reaches the patient's stop rules must BE a precaution.

`today_tasks` builds the patient's stop rules with
`generate_stop_rules_simple(exercise.precautions, lang)`, reading the
`precautions` column of the delivered row. The delivery INSERT bound that column
to `:notes` -- the model's general remarks -- while `Exercise.precautions`, the
field entities.py describes as "safety cautions while performing", was never
persisted at all. There is no `notes` column; the safety column had been
borrowed as one.

So a patient's on-screen "stop if..." list was populated from text never written
as a safety instruction, and the real precautions were dropped on the floor.
"""

from __future__ import annotations

from app.features.plan_generation.application.llm_functions import plan_tool_schema


def _exercise_schema() -> dict:
    schema = plan_tool_schema()
    return schema["properties"]["phases"]["items"]["properties"]["exercises"]["items"]


def test_the_model_can_author_a_precaution_at_all():
    """`additionalProperties: False` means an absent slot is unreachable."""
    ex = _exercise_schema()
    assert ex.get("additionalProperties") is False, "premise of this test"
    assert "precautions" in ex["properties"], (
        "the patient's stop rules come from this field; with no slot the model "
        "cannot write one however the prompt asks"
    )


def test_a_precaution_may_be_declined_but_not_invented():
    ex = _exercise_schema()
    assert "precautions" not in ex.get("required", []), (
        "forcing a precaution on every exercise invites invented cautions"
    )
    assert "null" in ex["properties"]["precautions"]["type"], (
        "OpenAI's strict schema forces every property into `required`, so "
        "declining is only expressible as null"
    )


def test_the_delivery_writer_persists_precautions_not_notes():
    """The binding itself, asserted on the statement rather than on prose."""
    import inspect

    from app.features.plan_generation.infrastructure import plan_writer

    # THE SQL LITERAL ONLY -- not the module, and NOT via `code_only`.
    #
    # `code_only` strips triple-quoted blocks as docstrings, which deletes the
    # very statement under test. And the raw module cannot be searched either:
    # the comment explaining this defect necessarily QUOTES `:notes`, so a
    # module-wide substring check matches the explanation and reports a fixed
    # bug as still present -- the exact way three earlier tests here were fooled.
    #
    # The SQL string contains no Python comments, so slicing it is both safe and
    # sufficient.
    src = inspect.getsource(plan_writer)
    start = src.index("INSERT INTO plan_exercises")
    sql = src[start : src.index('"""', start)]

    assert ":precautions" in sql, "the safety column is not bound to precautions"
    assert ":notes" not in sql, (
        "the model's general remarks are still being written into the column "
        "today_tasks turns into the patient's stop rules"
    )

    # And the column list still declares it, so the binding lines up.
    assert "precautions" in sql[: sql.index("VALUES")]
