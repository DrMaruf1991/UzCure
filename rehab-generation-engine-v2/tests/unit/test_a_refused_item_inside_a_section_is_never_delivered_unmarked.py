"""A verifier refusal inside a section governs the delivered item (LM-9).

Live on staging (job f03ecbe8, 2026-10-04): Call 3 refused
`diet_plan.additional_recommendations.0` while it supported the `diet_plan`
leaf. `consequential_plan_leaves` made the whole dict section ONE leaf, so the
refused path was "an author sentence beneath a verified leaf": it was withheld
from the statements only, the repair was skipped, and the recommendation was
delivered byte-identical with no finding. `prune_plan` could not remove it,
because it was not an enumerated unit.

Two roots, one class:
1. granularity: a dict section's nested list items had no verdict scope of
   their own;
2. resolution: a refused path beneath a SUPPORTED leaf was resolved in favour
   of the leaf, whatever the path held.

The barrier: every delivered item of a dict section is its own leaf, and a
content refusal of a path that resolves to delivered content beneath a leaf
governs that leaf (repaired, withheld or drafted, and disclosed). A sentence
that names no delivered content is still the author's justification only.
No provider is called: the bench's schema-driven double answers every stage.
"""

from __future__ import annotations


import pytest

from app.features.plan_generation.application.candidate_pipeline import (
    consequential_plan_leaves,
    prune_plan,
)
from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run

REFUSED_REC = "diet_plan.additional_recommendations.0"


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _author_with(statement_paths: list[str]):
    def author(req, value):
        value = candidate_hooks.author(req, value)
        diet = value["plan"]["diet_plan"]
        diet["additional_recommendations"] = ["first recommendation", "second recommendation"]
        diet["recommended_foods"] = [
            {"category": "first category", "examples": "first examples", "purpose": "first purpose"},
            {"category": "second category", "examples": "second examples", "purpose": "second purpose"},
        ]
        for path in statement_paths:
            value["statements"].append(
                {
                    "claim_path": path,
                    "text": f"the author's support for {path}",
                    "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": "case_history"},
                    "support_state": "SUPPORTED",
                }
            )
        return value

    return author


def _verify_refusing(path: str, **row):
    def verify(req, value):
        result = candidate_hooks.verify(req, value)
        rows = [r for r in result["verdicts"] if r["claim_path"] == path]
        if not rows:
            rows = [{"claim_path": path, "source_ids": [], "reason_codes": []}]
            result["verdicts"].append(rows[0])
        for r in rows:
            r.update(row)
        return result

    return verify


def _withheld_content(outcome) -> list[str]:
    gate = next(g for g in outcome.gates if g["gate"] == "content_authority")
    return gate["withheld_content_paths"]


def _finding_paths(outcome) -> set[str]:
    return {str(p) for f in outcome.findings for p in (f.get("paths") or [])}


def test_each_item_of_a_dict_section_is_its_own_leaf_and_prunable():
    plan = {
        "diet_plan": {
            "tailored_for": ["one"],
            "additional_recommendations": ["first", "second"],
            "recommended_foods": [{"category": "a"}, {"category": "b"}],
            "supplements": [],
        }
    }
    leaves = consequential_plan_leaves(plan)
    assert "diet_plan" not in leaves
    assert {"diet_plan.additional_recommendations.0", "diet_plan.additional_recommendations.1",
            "diet_plan.recommended_foods.0", "diet_plan.recommended_foods.1",
            "diet_plan.tailored_for"} <= set(leaves)
    assert "diet_plan.supplements" not in leaves, "empty structure is no question"
    pruned = prune_plan(plan, ["diet_plan.additional_recommendations.0"])
    assert pruned["diet_plan"]["additional_recommendations"] == ["second"]
    assert pruned["diet_plan"]["recommended_foods"] == plan["diet_plan"]["recommended_foods"]


def test_an_unrepairable_refusal_of_a_diet_item_withholds_that_item_and_says_so():
    outcome, provider = run(
        {
            **candidate_hooks.HOOKS,
            "author_grounded_rehabilitation_plan": _author_with([REFUSED_REC]),
            "verify_complete_artifact": _verify_refusing(
                REFUSED_REC, verdict="UNSUPPORTED", repairable=False,
                reason_codes=["CLINICAL_EVIDENCE_GAP"],
            ),
        }
    )
    assert outcome.disposition == "PROCEED"
    delivered = outcome.artifact["plan"]["diet_plan"]["additional_recommendations"]
    assert "first recommendation" not in delivered, "a refused item was delivered"
    assert "second recommendation" in delivered, "one refusal costs one item"
    assert REFUSED_REC in _withheld_content(outcome)
    assert REFUSED_REC in _finding_paths(outcome)
    assert len(outcome.logical_stages) == 3


def test_a_repairable_refusal_of_a_diet_item_withholds_that_item_and_says_so():
    """Was: ... buys the repair for that item. Under the three-call contract the
    item is never folded away unmarked and never repaired: the gate classifies
    it repairable, it is withheld alone and named to the doctor."""
    repair_requests: list = []

    def repair(req, value):
        repair_requests.append(req)
        return candidate_hooks.repair(req, value)

    outcome, provider = run(
        {
            **candidate_hooks.HOOKS,
            "author_grounded_rehabilitation_plan": _author_with([REFUSED_REC]),
            "verify_complete_artifact": _verify_refusing(
                REFUSED_REC, verdict="UNSUPPORTED", repairable=True,
                reason_codes=["CLINICAL_EVIDENCE_GAP"],
                repair_instruction="Remove or source this recommendation.",
            ),
            "repair_rejected_artifact_paths": repair,
        }
    )
    assert repair_requests == [] and len(provider.calls) == 3
    gate = next(g for g in outcome.gates if g.get("gate") == "repair")
    assert REFUSED_REC in gate["repairable"], "the refused item was folded away, not judged"
    assert gate["decision"] == "skipped"
    delivered = outcome.artifact["plan"]["diet_plan"]["additional_recommendations"]
    assert "first recommendation" not in delivered
    assert "second recommendation" in delivered, "one refusal costs one item"
    assert REFUSED_REC in _withheld_content(outcome)
    assert REFUSED_REC in _finding_paths(outcome)
    assert len(outcome.logical_stages) == 3


def test_a_refusal_beneath_an_item_governs_the_item():
    """`purpose` of one food row is delivered content inside the row's leaf."""
    path = "diet_plan.recommended_foods.0.purpose"
    outcome, _ = run(
        {
            **candidate_hooks.HOOKS,
            "author_grounded_rehabilitation_plan": _author_with([path]),
            "verify_complete_artifact": _verify_refusing(
                path, verdict="CONTRADICTED", repairable=False,
                reason_codes=["PATIENT_FACT_CONFLICT"],
            ),
        }
    )
    assert outcome.disposition == "PROCEED"
    foods = outcome.artifact["plan"]["diet_plan"]["recommended_foods"]
    assert [row["category"] for row in foods] == ["second category"]
    assert "diet_plan.recommended_foods.0" in _withheld_content(outcome)
    assert _finding_paths(outcome) & {path, "diet_plan.recommended_foods.0"}


def test_a_refused_field_of_a_registry_exercise_makes_it_a_doctor_draft():
    path = "phases.0.exercises.0.notes"
    outcome, _ = run(
        {
            **candidate_hooks.HOOKS,
            "author_grounded_rehabilitation_plan": _author_with([path]),
            "verify_complete_artifact": _verify_refusing(
                path, verdict="UNSUPPORTED", repairable=False,
                reason_codes=["CLINICAL_EVIDENCE_GAP"],
            ),
        }
    )
    assert outcome.disposition == "PROCEED"
    assert "phases.0.exercises.0" in outcome.artifact["exercise_drafts"], (
        "an exercise whose delivered field was refused was presented as verified"
    )
    assert any(f["kind"] == "exercise_awaiting_doctor" for f in outcome.findings)


def test_a_citation_scope_refusal_beneath_a_leaf_buys_no_repair_and_is_recorded():
    """UNSUPPORTED + PROVENANCE_INCOMPLETE is, by the verify prompt's own
    definition, a statement true to the facts that cited the wrong fact. It is
    the f03ecbe8 shape; the leaf's content is judged by the leaf's question."""
    path = "phases.0.exercises.0.notes"
    repairs: list = []

    def repair(req, value):
        repairs.append(req)
        return candidate_hooks.repair(req, value)

    outcome, provider = run(
        {
            **candidate_hooks.HOOKS,
            "author_grounded_rehabilitation_plan": _author_with([path]),
            "verify_complete_artifact": _verify_refusing(
                path, verdict="UNSUPPORTED", repairable=True,
                reason_codes=["PROVENANCE_INCOMPLETE"], repair_instruction="Cite fact-2.",
            ),
            "repair_rejected_artifact_paths": repair,
        }
    )
    assert outcome.disposition == "PROCEED"
    assert not repairs and len(provider.calls) == 3, "no call the content did not need"
    assert not outcome.artifact["exercise_drafts"]
    gate = next(g for g in outcome.gates if g.get("decision") == "promoted")
    assert gate["promoted_descendant_refusals"] == [
        {"refused_path": path, "leaf": "phases.0.exercises.0", "verdict": "UNSUPPORTED",
         "scope": "citation_only_not_promoted"}
    ]


def test_a_refused_sentence_naming_no_delivered_content_costs_only_the_sentence():
    """The author's justification beneath a leaf is not the leaf's content."""
    path = "phases.0.exercises.0.rationale"  # no such field in the delivered plan
    outcome, _ = run(
        {
            **candidate_hooks.HOOKS,
            "author_grounded_rehabilitation_plan": _author_with([path]),
            "verify_complete_artifact": _verify_refusing(
                path, verdict="UNSUPPORTED", repairable=True,
                reason_codes=["CLINICAL_EVIDENCE_GAP"], repair_instruction="Cite support.",
            ),
        }
    )
    assert outcome.disposition == "PROCEED"
    assert not outcome.artifact["exercise_drafts"]
    assert len(outcome.artifact["plan"]["phases"][0]["exercises"]) == 1
    assert path in set(outcome.withheld_paths)
    assert path not in _withheld_content(outcome)
