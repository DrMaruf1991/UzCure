"""Case5 verifier299 already made its sole second-phase exercise unrepairable.

Since 2026-09-29 the timeline row of this grid reads differently: the one
programme-length claim (`plan_metadata.total_duration_weeks`) is never pruned
and never fatal. Refused in any class, it is delivered with its authored value
and the server-derived day counts, marked AWAITING_DOCTOR in the signed
artifact record, and approval waits for the doctor's confirmation. Staging jobs
2f1369c6, d406fb99 and ca0ed57c were stopped before the bounded repair on
exactly such a verdict; thirteen jobs in all failed "states no length".

Under the three-call contract (owner, 2026-10-09) no repair is bought beside any
verdict, so the grid states only what each verdict does to the delivered plan,
after exactly three calls: a refuted registry exercise is withheld (its phase
delivered empty for the doctor), an unsupported one is the doctor's draft; a
refused goal makes the plan incomplete (a claim_unverified draft of verified
content only); a refused safety section is delivered empty for the doctor.
"""

import pytest

from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run

THREE = ["assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"]


@pytest.mark.parametrize(
    "verdict, provider_repairable",
    [
        ("INSUFFICIENT_INFORMATION", True),
        ("CONTRADICTED", False),
        ("POLICY_VIOLATION", False),
    ],
)
@pytest.mark.parametrize(
    "withheld",
    [
        {"phases.0.exercises.0"},
        {"phases.0.goal"},
        {"plan_metadata.total_duration_weeks"},
        {"safety_alerts"},
    ],
)
def test_each_existing_verdict_has_its_one_outcome_and_no_repair_beside_it(
    verdict, provider_repairable, withheld, monkeypatch
):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    verification_calls = []

    def verify(req, value):
        verification_calls.append(req)
        result = candidate_hooks.verify(req, value)
        for row in result["verdicts"]:
            if row["claim_path"] in withheld:
                row.update(
                    verdict=verdict,
                    repairable=provider_repairable,
                    reason_codes=["CLINICAL_PHASE_APPLICABILITY_UNKNOWN"],
                    repair_instruction="Use only supplied applicable support.",
                )
        return result

    outcome, provider = run({**candidate_hooks.HOOKS, "verify_complete_artifact": verify})
    assert [c.stage for c in provider.calls] == THREE and len(verification_calls) == 1
    assert len(outcome.logical_stages) == 3
    assert not outcome.repair_used
    if withheld == {"phases.0.goal"}:
        # One delivery path (R-W7-1): the goal is withheld and named; approval refuses it blank.
        from app.features.plan_generation.application.approval_use_case import _blank_required_leaves

        assert outcome.disposition == "PROCEED", outcome.findings
        assert "phases.0.goal" in outcome.withheld_paths and outcome.artifact["plan"]["phases"][0]["goal"] == ""
        assert "phases.0.goal" in _blank_required_leaves(outcome.artifact["plan"])
        return
    assert outcome.disposition == "PROCEED", outcome.findings
    if withheld == {"plan_metadata.total_duration_weeks"}:
        # THE TIMELINE IS NEVER FATAL: delivered with its authored value and the
        # derived day counts, marked AWAITING_DOCTOR.
        assert "plan_metadata.total_duration_weeks" not in outcome.withheld_paths
        assert outcome.artifact["timeline"]["state"] == "AWAITING_DOCTOR"
        assert outcome.artifact["plan"]["phases"][0]["duration_days"] == 56
    elif withheld == {"phases.0.exercises.0"}:
        if verdict == "INSUFFICIENT_INFORMATION":
            # Not refuted: the registry exercise is the doctor's draft (job f877d26c).
            assert "phases.0.exercises.0" in outcome.artifact["exercise_drafts"]
        else:
            # Refuted: withheld, its phase delivered empty for the doctor (HX L-06).
            assert outcome.artifact["plan"]["phases"][0]["exercises"] == []
            assert any(f.get("kind") == "phase_exercises_awaiting_doctor" for f in outcome.findings)
    else:
        assert withheld <= set(outcome.withheld_paths)
        assert outcome.artifact["plan"]["safety_alerts"] == []
