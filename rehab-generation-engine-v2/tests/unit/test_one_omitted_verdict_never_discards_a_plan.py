"""One verdict the verifier omits is classified ONCE, and never discards a verified plan (Fable audit 11, F11-7).

Under the signed staging policy (`explicit_need_states` on) the pipeline classifies an unanswered registry exercise
as a doctor DRAFT (registry_binding._DRAFTABLE_VERDICTS, NO_VERDICT) and an unanswered programme length as
timeline AWAITING_DOCTOR, and delivers both under their approval gates. `build_coverage` then classified the same
leaf a second time: no verdict -> coverage state missing -> TECHNICAL_FAILURE, not withheld, and the coverage stop
discarded the whole plan (GENERATION_DRAFT_MODEL_OUTPUT_UNUSABLE, 0 phases). Measured on 1996918 and c9e4d9f. The
bench policy skips coverage, so the default suite never saw it.

Invariant: a row the pipeline delivers under a doctor gate is never a server fault; it stays non-SUPPORTED (never
independently verified) and the doctor confirms it by approving. A delivered row with no gate still stops.
"""

from __future__ import annotations

from app.features.plan_generation.application.recommendation_coverage import build_coverage
from tests.contract_conformance import harness


def _omit(path):
    def transform(strict, wire):
        return {**wire, "verdicts": [row for row in wire["verdicts"] if row["claim_path"] != path]}
    return transform


def test_an_unanswered_registry_exercise_is_a_doctor_draft_and_the_plan_is_delivered():
    outcome, provider = harness.run("verify_complete_artifact", _omit("phases.0.exercises.0"))
    assert provider.seen, "the verifier was called"
    assert outcome.disposition == "PROCEED", (outcome.failure, outcome.findings[-1:])
    artifact = outcome.artifact
    assert artifact.get("delivery") != "DOCTOR_DRAFT", artifact.get("draft")
    assert artifact["plan"]["phases"][0]["exercises"], "the drafted exercise is delivered"
    assert set(artifact["exercise_drafts"]) == {"phases.0.exercises.0"}
    row = next(r for r in artifact["recommendation_coverage"]["recommendations"]
               if r["claim_path"] == "phases.0.exercises.0")
    assert row["state"] != "SUPPORTED" and row["doctor_gated"] and not row["withheld"]


def test_an_unanswered_programme_length_awaits_the_doctor_and_the_plan_is_delivered():
    outcome, _ = harness.run("verify_complete_artifact", _omit("plan_metadata.total_duration_weeks"))
    assert outcome.disposition == "PROCEED", (outcome.failure, outcome.findings[-1:])
    assert outcome.artifact.get("delivery") != "DOCTOR_DRAFT", outcome.artifact.get("draft")
    assert outcome.artifact["timeline"]["state"] == "AWAITING_DOCTOR"


def test_a_verifier_that_answers_nothing_delivers_nothing_approvable_unexamined():
    """0 of N answered: every leaf is withheld or under a doctor gate, and approval refuses the plan as delivered."""
    from tests.never_fail_support import assert_every_verifier_refusal_withholds

    outcome, _ = harness.run("verify_complete_artifact", lambda strict, wire: {**wire, "verdicts": []})
    assert outcome.disposition == "PROCEED", outcome.failure
    assert_every_verifier_refusal_withholds(outcome.artifact, "no-such-id")
    assert not any(r["state"] == "SUPPORTED" for r in outcome.artifact["recommendation_coverage"]["recommendations"])


def _coverage(**kwargs):
    return build_coverage(
        claims=[{"claim_path": "phases.0.exercises.0", "text": "e", "server_leaf": True},
                {"claim_path": "phases.0.goal", "text": "g", "server_leaf": True}],
        verdicts=[], candidates=[], evidence=[], assessment={}, withheld_paths=[], language="ru",
        delivered_paths={"phases.0.exercises.0": "phases.0.exercises.0", "phases.0.goal": "phases.0.goal"},
        **kwargs,
    )["recommendations"]


def test_only_the_pipelines_gated_delivery_is_doctor_gated_and_nothing_becomes_supported():
    rows = {r["claim_path"]: r for r in _coverage(drafted_paths=["phases.0.exercises.0"])}
    assert rows["phases.0.exercises.0"]["doctor_gated"]
    # A delivered leaf with no verdict and no gate is still the server fault the stop refuses.
    assert not rows["phases.0.goal"]["doctor_gated"] and not rows["phases.0.goal"]["withheld"]
    assert {r["state"] for r in rows.values()} == {"TECHNICAL_FAILURE"}
    assert all(r["review_dependency"] is None for r in rows.values())
    assert not any(r["doctor_gated"] for r in _coverage())
