"""A plan must be able to say when to STOP, not only when to advance.

`rehab_phases.regression_criteria` has existed as a column since the table was
created, and `phase_progression.py` READS it to decide whether a patient should
be stepped back to the previous phase. Nothing ever wrote it:

    tool schema        no slot -> the model could not emit it
    entities.py        no field -> it could not survive into the plan
    plan_writer.py     not in the INSERT column list -> never persisted

So the column was NULL for every phase of every plan ever delivered,
`_parse_criteria(None)` returned an empty list, and the regression branch could
not fire for any patient. The endpoint, the criteria parser and the phase model
were all correct and all fed by nothing -- the same shape as
`monitoring_parameters`, where a complete downstream mechanism sits behind a
field no one populates.

These tests pin the whole chain, because a partially wired field is worse than
an absent one: it looks supported and still never fires.
"""

from __future__ import annotations

import json

from app.features.plan_generation.domain.entities import Phase


def _phase(**kw):
    base = dict(
        phase_number=1,
        phase_name="Protected mobilisation",
        duration="2 weeks",
        goal="Restore pain-free range",
        exercises=[{"name": "Heel slides", "frequency": "daily", "days_per_week": 7, "notes": "", "has_video": False}],
    )
    base.update(kw)
    return Phase.model_validate(base)


def test_the_entity_can_carry_a_step_back_rule():
    p = _phase(regression_criteria="Effusion returns, or pain >6/10 persisting 48h")
    assert p.regression_criteria == "Effusion returns, or pain >6/10 persisting 48h"


def test_it_stays_optional_so_no_plan_is_forced_to_invent_one():
    """Absent is a valid state; it must never force a retry or fail a plan."""
    assert _phase().regression_criteria == ""


def test_the_model_is_actually_offered_the_slot():
    """Without a schema slot the field can only ever be empty."""
    from app.features.plan_generation.application.llm_functions import plan_tool_schema

    schema = json.dumps(plan_tool_schema())
    assert "regression_criteria" in schema, (
        "the LLM output schema uses additionalProperties:False -- a field with "
        "no slot cannot be emitted at all"
    )


def test_the_insert_writes_the_column_phase_progression_reads():
    """Pin the writer against the exact column name the reader uses."""
    import inspect

    from app.features.plan_generation.infrastructure import plan_writer

    src = inspect.getsource(plan_writer)
    assert "regression_criteria" in src
    insert = src[src.index("INSERT INTO rehab_phases") : src.index("RETURNING id, phase_number")]
    assert "regression_criteria" in insert, (
        "the column must be in the INSERT itself, not merely mentioned nearby"
    )
