"""The plan output schema's exercise schedule (the prompt builder that shared
this file was deleted with the incumbent in P1-T13)."""

from __future__ import annotations


def test_output_schema_requires_days_per_week():
    """The exercise output schema must REQUIRE days_per_week so every generated
    exercise carries a language-independent schedule."""
    from app.features.plan_generation.application.llm_functions import plan_tool_schema

    ex = plan_tool_schema()["properties"]["phases"]["items"]["properties"]["exercises"][
        "items"
    ]
    assert "days_per_week" in ex["required"]
    dpw = ex["properties"]["days_per_week"]
    # PL-3: the key is required, the value may be null ("the record does not
    # state a weekly schedule"); a number is never forced.
    assert dpw["type"] == ["integer", "null"] and dpw["minimum"] == 1 and dpw["maximum"] == 7
