"""A calendar field the verifier cannot place goes to the doctor, never to a paid repair.

LEDGER audit-2 C.6-1 (= AUDIT-MAIN Q20): plan_metadata.start_date,
post_discharge_cap_weeks and reward_day are sent to Call 3 with their meaning;
an INSUFFICIENT_INFORMATION verdict on them was re-classed as a repairable
UNSUPPORTED, so date and week arithmetic bought a repair + recheck (~$0.10,
~22 s). Reproduced through the real pipeline it is worse: a repair that withheld
the fields left the required integer post_discharge_cap_weeks empty and the job
ended TECHNICAL_FAILURE missing_required_fields after four paid calls.

Now no refusal of these paths is repairable. start_date and reward_day are
withheld to their entity defaults (a null start date is an unscheduled draft
that approval refuses until the doctor sets it); the cap, which has no neutral
value, is delivered as authored and named unverified; one
SCHEDULING_AWAITING_DOCTOR finding (four languages) names them.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application.review_localization import finding_detail
from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run

FIELDS = ["plan_metadata.start_date", "plan_metadata.post_discharge_cap_weeks", "plan_metadata.reward_day"]


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


@pytest.mark.parametrize("verdict", ["INSUFFICIENT_INFORMATION", "UNSUPPORTED"])
def test_a_refused_calendar_field_buys_no_repair_and_the_plan_is_delivered(verdict):
    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        if req.generation_stage == "verify_complete_artifact":
            for row in value["verdicts"]:
                if row["claim_path"] in FIELDS:
                    row.update(verdict=verdict, reason_codes=["DATE_NOT_PLACEABLE"], repairable=True,
                               support_in_context=True, repair_instruction="set it consistently")
        return value

    outcome, provider = run({**candidate_hooks.HOOKS, "verify_complete_artifact": verify})
    stages = [call.stage for call in provider.calls]
    assert "repair_rejected_artifact_paths" not in stages, stages
    assert outcome.disposition == "PROCEED", outcome.failure
    meta = outcome.artifact["plan"]["plan_metadata"]
    assert meta["start_date"] is None, "an unverified start date is left for the doctor"
    assert isinstance(meta["post_discharge_cap_weeks"], int)
    found = [f for f in outcome.findings if f.get("kind") == "scheduling_awaiting_doctor"]
    assert found and "plan_metadata.start_date" in found[0]["paths"]
    assert found[0]["delivered_unverified"] == ["plan_metadata.post_discharge_cap_weeks"]
    for language in ("en", "ru", "uz", "uz-cyrl"):
        assert finding_detail(found[0], language)
