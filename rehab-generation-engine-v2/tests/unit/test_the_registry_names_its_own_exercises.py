"""HX D-08 / F§2.3 / A-3: the author wrote fields the server overwrites.

Registry exercise names. `Exercise.name` was required of the author for every
exercise, and `bind_media` replaced it on every registry exercise with the
registry's own reviewed display name in the plan language (forensic 2026-10-01:
73 of 75 registry exercises rebound on eede7418, 57 on b480a3b7). The author
re-translated owned content on every plan and the server threw it away. Now the
author leaves a registry exercise's name empty and the server names it from the
registry before the plan is graded; an exercise with no registry id still needs
the author's name (the plan body refuses an empty one).

Phase fields. The one phase field the server sets over an authored value is a
single-phase plan's `duration_days` (derive_timeline): the authored number is
read, compared with the verified total and disclosed when it differs
(PHASE_SPLIT_DOES_NOT_MATCH_TOTAL, ledger OM-78), so it is not thrown away.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application import llm_functions as lf
from app.features.plan_generation.application.pipeline.plan_metadata import derive_timeline
from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _exercise_schema():
    return (
        lf.GROUNDED_REHAB_PLAN_SCHEMA["properties"]["plan"]["properties"]["phases"]["items"]
        ["properties"]["exercises"]["items"]
    )


def test_the_author_is_told_to_leave_a_registry_name_to_the_server():
    description = (_exercise_schema()["properties"]["name"].get("description") or "").lower()
    assert "empty string" in description and "registry" in description


def test_a_registry_exercise_without_an_authored_name_is_named_by_the_registry():
    def unnamed(req, value):
        value = candidate_hooks.author(req, value)
        for phase in value["plan"]["phases"]:
            for exercise in phase["exercises"]:
                if exercise.get("exercise_id"):
                    exercise["name"] = ""
        return value

    outcome, _ = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": unnamed})
    assert outcome.disposition == "PROCEED", outcome.findings
    names = [
        exercise["name"]
        for phase in outcome.artifact["plan"]["phases"]
        for exercise in phase["exercises"]
    ]
    assert names and all(name.strip() for name in names)
    # Filling an empty name is binding, not a rebind of authored text.
    assert outcome.registry_names_rebound == []


def test_a_single_phase_authored_length_is_read_and_disclosed_not_dropped():
    plan = {
        "plan_metadata": {"total_duration_weeks": 4},
        "phases": [{"phase_number": 1, "duration_days": 21}],
    }
    body, record = derive_timeline(plan)
    assert body["phases"][0]["duration_days"] == 28
    assert record["authored"] == {"phases.0.duration_days": 21}
    assert "PHASE_SPLIT_DOES_NOT_MATCH_TOTAL" in record["problems"]
