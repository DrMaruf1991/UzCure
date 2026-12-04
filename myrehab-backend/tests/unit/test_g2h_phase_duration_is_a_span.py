"""A phase duration must be a week span, not a sentence.

MEASURED. Staging build b6969ef, English case, job a2a86ea0 — a plan that
SUCCEEDED. All three of its phases carry the identical duration string:

    "Within the requested 12-week rehabilitation program."

Two consequences, both real:

* the doctor is told nothing. Three phases that each claim the whole programme
  are not a schedule, and `total_duration_weeks MUST cover the latest week named
  in any phase duration` (the authoring rule) cannot be checked against prose.
* it fails verification for the right reason. A duration is the one claim class
  that is mechanically checkable against the plan itself, so the verifier judges
  it through the derived-structure channel; three phases claiming one span is an
  internal contradiction. On the Russian run of the same corpus
  (job 24dcd759) `phases.2.duration` was rejected, had no withhold exit — a
  phase is deliberately not a withholdable unit — and the generation was lost.

So the malformed duration is one of the roots of that loss, alongside the
correction-contract defect fixed separately. The prevention layer is the
schema: a length bound plus a required digit makes the sentence unemittable,
and the authoring rule states the shape in words.
"""
from __future__ import annotations

import re

import pytest

jsonschema = pytest.importorskip("jsonschema")

from app.features.plan_generation.application.llm_functions import plan_tool_schema  # noqa: E402

MEASURED_BAD = "Within the requested 12-week rehabilitation program."
GOOD = ["Weeks 1-4", "Weeks 5–8", "Недели 1-4", "1-4 hafta", "1-4 ҳафта", "Week 12"]
BAD = [
    MEASURED_BAD,
    "Throughout the rehabilitation programme",
    "As tolerated by the patient",
    "",
]


def _duration_schema() -> dict:
    schema = plan_tool_schema()
    return schema["properties"]["phases"]["items"]["properties"]["duration"]


def test_the_measured_sentence_is_rejected_by_the_schema():
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(MEASURED_BAD, _duration_schema())


@pytest.mark.parametrize("value", GOOD)
def test_a_week_span_in_any_of_the_four_languages_is_accepted(value):
    jsonschema.validate(value, _duration_schema())


@pytest.mark.parametrize("value", BAD)
def test_prose_without_a_week_number_is_rejected(value):
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(value, _duration_schema())


def test_the_bound_is_stated_in_the_schema_not_only_in_the_prompt():
    schema = _duration_schema()
    assert schema["type"] == "string"
    assert schema["maxLength"] <= 40
    assert re.search(r"\\d", schema["pattern"]), "a duration must carry a week number"
