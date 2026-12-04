"""VIDEO NOT REQUIRED must be a state the system can actually express.

The constants existed (`VIDEO_STATUS_NOT_REQUIRED`, `video_is_a_gap()`) and were
unit-tested — with ZERO production callers. The state never reached the plan:
`Exercise` carried only `has_video: bool` + `video_url`, which collapses two
clinically DIFFERENT facts into one indistinguishable `false`:

  * this exercise does not need a movement demonstration — a COMPLETE state;
  * a demonstration would help and we do not have one — the only one a doctor
    can act on.

So the doctor could not tell a deliberate no-demonstration exercise from a
missing asset, and the review panel promised "an inspectable demonstration or an
explicit exception" while offering no control to record that exception.

Classifying the registry data is a clinical judgement and is NOT done here. This
makes the state representable end-to-end, so that classification has somewhere
to land — without it, classifying the data would change nothing a doctor sees.
"""

from __future__ import annotations



def test_not_required_is_never_treated_as_a_gap():
    """The contract: video = null is complete, not incomplete."""
    from app.models.exercise_library import video_is_a_gap

    assert video_is_a_gap("not_required") is False
    assert video_is_a_gap("placeholder") is True
    assert video_is_a_gap("unavailable") is True


def test_the_entity_can_carry_the_state():
    from app.features.plan_generation.domain.entities import Exercise

    assert "media_state" in Exercise.model_fields
    # Server-set: the model must not be able to author its own exception.
    from app.features.plan_generation.application.llm_functions import plan_tool_schema

    schema = plan_tool_schema()
    assert "media_state" not in str(schema), (
        "media_state must not be in the LLM tool schema; a model that can "
        "declare 'no demonstration needed' can silence any exercise it likes"
    )
