"""A body already missing mandatory content ends as a draft; nothing is bought to restore it.

Was: a verdict-only recheck cannot repair a body already missing mandatory
content (the repair was bought for the rest, the recheck only when the body was
still viable). Under the three-call contract (owner, 2026-10-09) no repair and
no recheck exist, so the grid keeps its contract form: after exactly three
calls, a refused MANDATORY leaf (a phase goal or name) ends the run typed as
claim_unverified, a doctor draft holding only verified content; a refusal the
doctor can complete (a safety section, the programme length, a registry
exercise) proceeds with that item withheld, drafted or gated for the doctor.
"""

import pytest

from tests.bench import candidate_hooks

from tests.unit.test_candidate_final_plan_contract import run

THREE = ["assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"]


def _refusing(paths):
    def verify(req, value):
        result = candidate_hooks.verify(req, value)
        for row in result["verdicts"]:
            if row["claim_path"] in paths:
                row.update(verdict="UNSUPPORTED", repairable=True, reason_codes=["NO_EVIDENCE_FOR_PHASE_TIMING"])
        return result

    return verify


@pytest.mark.parametrize(
    "refused, doctor_writes",
    [
        # One delivery path (R-W7-1): a refused phase text is withheld and the doctor writes it.
        ({"phases.0.goal"}, True),
        ({"phases.0.phase_name"}, True),
        # A registry exercise the verifier could not support is the doctor's
        # draft (jobs 00bdaa68, f877d26c), never a lost plan.
        ({"phases.0.exercises.0"}, False),
        # The one timeline claim is never pruned: it is delivered awaiting the
        # doctor's confirmation (2026-09-29; staging job e47f9efb).
        ({"plan_metadata.total_duration_weeks"}, False),
        ({"safety_alerts"}, False),  # existing doctor-completable absence
    ],
)
def test_a_refused_mandatory_leaf_ends_as_a_verified_draft_and_nothing_is_bought(refused, doctor_writes, monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    outcome, provider = run({**candidate_hooks.HOOKS, "verify_complete_artifact": _refusing(refused)})
    assert [c.stage for c in provider.calls] == THREE
    assert len(outcome.logical_stages) == 3
    assert not outcome.repair_used and outcome.repaired_paths == []
    if doctor_writes:
        from app.features.plan_generation.application.approval_use_case import _blank_required_leaves

        assert outcome.disposition == "PROCEED", outcome.findings
        assert refused <= set(outcome.withheld_paths)
        assert refused <= set(_blank_required_leaves(outcome.artifact["plan"])), "approval waits for the doctor"
        return
    assert outcome.disposition == "PROCEED", outcome.findings
    if refused == {"phases.0.exercises.0"}:
        assert "phases.0.exercises.0" in outcome.artifact["exercise_drafts"]
    elif refused == {"plan_metadata.total_duration_weeks"}:
        assert not (refused & set(outcome.withheld_paths)), "kept for the doctor to confirm"
        assert outcome.artifact["timeline"]["state"] == "AWAITING_DOCTOR"
    else:
        assert refused <= set(outcome.withheld_paths)
        assert any(f.get("kind") == "safety_section_awaiting_doctor" for f in outcome.findings)
