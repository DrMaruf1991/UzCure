"""Call 1 states whether this patient needs a phased progression; the author
writes phases from that answer.

LEDGER PL-2, owner decision (ledger/decisions.md, 2026-10-04): "Call 1 asks
whether the case needs a phased progression (evidence-grounded, per patient);
the author writes phases only from that answer and sources". Measured: one
phase on 18 of 18 recorded plans. Nothing in Calls 1-3 asked whether the
patient's situation called for a progression, so the author's phase count was
whatever it defaulted to and nobody could tell a reasoned single phase from
an unconsidered one.

Call 1 now answers `progression_need` (phased or not, the ordered phase
purposes, the source ids that ground it). The server keeps it only when it
cites this episode's own sources, hands it to the author, and when the
authored phase count differs it raises a doctor finding; it never rewrites,
adds or removes a phase. No phase template, count or clinical constant.
"""

from __future__ import annotations

import json

import pytest

from app.features.plan_generation.application.llm_functions import PATIENT_CONTEXT_ASSESSMENT_SCHEMA
from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _scenario(need):
    seen = {}

    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        source = candidate_hooks._supplied_ids(req)[0]
        built = need(source)
        if built is None:
            value.pop("progression_need", None)
        else:
            value["progression_need"] = built
        return value

    def author(req, value):
        seen["need"] = json.loads(req.user_message or "{}").get("progression_need")
        return candidate_hooks.author(req, value)

    outcome, _ = run({**candidate_hooks.HOOKS, "assess_patient_context": assess,
                      "author_grounded_rehabilitation_plan": author})
    return outcome, seen.get("need")


def _differs(outcome):
    return [f for f in outcome.findings if f.get("kind") == "phase_structure_differs_from_assessment"]


def test_the_assessment_schema_asks_the_question():
    assert "progression_need" in PATIENT_CONTEXT_ASSESSMENT_SCHEMA["properties"]


def test_a_grounded_phased_need_reaches_the_author_and_a_mismatch_is_named():
    def need(source):
        return {"phased": True, "reason": "r", "source_ids": [source],
                "phases": [{"purpose": "first", "source_ids": [source]},
                           {"purpose": "second", "source_ids": [source]}]}

    outcome, forwarded = _scenario(need)
    assert forwarded and forwarded["phased"] is True and len(forwarded["phases"]) == 2
    assert outcome.artifact is not None
    assert len(outcome.artifact["plan"]["phases"]) == 1, "the server never adds a phase"
    assert _differs(outcome)


def test_a_single_programme_need_matching_the_plan_raises_nothing():
    outcome, forwarded = _scenario(lambda source: {"phased": False, "reason": "r", "source_ids": [source], "phases": []})
    assert forwarded and forwarded["phased"] is False
    assert not _differs(outcome)


def test_an_ungrounded_need_is_not_forwarded():
    outcome, forwarded = _scenario(lambda source: {"phased": True, "reason": "r", "source_ids": ["invented"], "phases": []})
    assert forwarded is None
    assert not _differs(outcome)
    assert outcome.artifact is not None
