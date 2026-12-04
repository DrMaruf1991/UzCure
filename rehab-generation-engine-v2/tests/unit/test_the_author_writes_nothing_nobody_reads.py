"""HX B-09 / L-17: Call 2 was paid to write fields nobody reads.

`clarifications_requested` (a top-level author array) had no reader anywhere in
app/; per-claim questions travel in each statement's `clarification_request`.
`plan.actions` (approve / edit / reject button labels) is UI chrome the web
client resolves from its own four-language locale files
(apps/web/scripts/check-plan-leaf-coverage.mjs: "Server-supplied label. The UI
resolves its own"), yet the strict wire made the author write all three labels
on every plan (forensic 2026-10-01 B-tokens: 137 + 33 output tokens per run).

Now the author's schema carries neither; the server owns `actions`; an answer
recorded before the change (which carries both) is still read, with the retired
keys dropped before it is graded. The third half of L-17, "three fact-coverage
authorities", has no code in v2: none of `required_fact_coverage`,
`derive_fact_coverage` or `required_fact_ids_by_path` exists at the v2 baseline
(44d9f78) or since.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.features.plan_generation.application import llm_functions as lf
from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run

APP = Path(lf.__file__).resolve().parents[3]


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def test_the_author_schema_has_no_unread_field():
    schema = lf.GROUNDED_REHAB_PLAN_SCHEMA
    assert "clarifications_requested" not in schema["properties"]
    plan = schema["properties"]["plan"]
    assert "actions" not in plan["properties"]
    assert "actions" not in (plan.get("required") or [])
    # The delivered (API) plan still has its actions object, owned by the server.
    assert "actions" in lf.delivered_plan_schema()["properties"]


def test_the_server_owns_the_action_labels_on_every_delivered_plan():
    seen = {}

    def author(req, value):
        seen["plan_properties"] = set(req.tool_schema["properties"]["plan"]["properties"])
        return candidate_hooks.author(req, value)

    outcome, _ = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author})
    assert outcome.disposition == "PROCEED", outcome.findings
    assert "actions" not in seen["plan_properties"]
    assert outcome.artifact["plan"]["actions"] == lf.SERVER_PLAN_ACTIONS


def test_an_answer_recorded_before_the_change_is_still_read():
    def recorded(req, value):
        value = candidate_hooks.author(req, value)
        value["clarifications_requested"] = ["a question nobody read"]
        value["plan"]["actions"] = {"approve_button": "Approve", "edit_button": "Edit", "reject_button": "Reject"}
        return value

    outcome, _ = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": recorded})
    assert outcome.disposition == "PROCEED", outcome.findings
    assert outcome.artifact["plan"]["actions"] == lf.SERVER_PLAN_ACTIONS


def test_no_fact_coverage_authority_exists():
    names = ("required_fact_coverage", "derive_fact_coverage", "required_fact_ids_by_path")
    found = [
        f"{path.relative_to(APP)}:{name}"
        for path in (APP / "app").rglob("*.py")
        for name in names
        if name in path.read_text(encoding="utf-8")
    ]
    assert found == []
