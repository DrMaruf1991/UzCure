"""Plan-level goals that end up empty are disclosed like every other section.

LEDGER HX CB§12 (goals) and OM-80 (goals 0/0/0/1 on the live jobs): the author
schema carries plan-level `goals`, but `undisclosed_empty_sections` did not list
them, so a plan without goals and without a stated reason read as complete.
"""

from __future__ import annotations

import pytest

from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _author(goals, omitted=None):
    def author(req, value):
        value = candidate_hooks.author(req, value)
        value["plan"]["goals"] = goals
        if omitted is not None:
            value["plan"]["omitted_sections"] = omitted
        return value
    return author


def _undisclosed(outcome):
    return [p for f in outcome.findings if f.get("kind") == "undisclosed_empty_sections" for p in f.get("paths") or []]


def test_empty_goals_with_no_reason_are_named():
    outcome, _ = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": _author([], [])})
    assert outcome.artifact is not None
    assert "goals" in _undisclosed(outcome)


def test_empty_goals_with_a_stated_reason_are_not_named():
    omitted = [{"section": "goals", "reason": "the record states none", "section_keys": ["goals"]}]
    outcome, _ = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": _author([], omitted)})
    assert "goals" not in _undisclosed(outcome)
