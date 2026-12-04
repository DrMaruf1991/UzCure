"""A conflict the policy lets through is shown on the plan, not dropped.

Staging job 0268b2d5 (2026-09-22) held at 3/10 on three case-vs-chart
conflicts: metformin 500 mg typed against 850 mg charted, amlodipine charted
but not typed, and a stroke case against an old post-joint-surgery plan. The
owner's rule is that a started generation finishes and the doctor decides, so
the staging bundle now grades contradictions PROCEED.

That is only safe if the doctor still sees them. A succeeded run kept nothing
but `finding_kinds` counts, so a PROCEED contradiction reached no screen. The
review screen already renders `__meta.safety.clinical_gap_disclosures` under
"Clinical context needing review"; the conflicts now go there.
"""

from __future__ import annotations

from app.features.plan_generation.application.candidate_runner import to_generation_outcome
from tests.bench.schema_double import SchemaDrivenProvider
from tests.bench import candidate_hooks
from tests.unit.test_candidate_three_stage_pipeline import _run
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.policy.engine import Finding
import pytest

DOSE = {
    "rule_kind": "FACT_CONTRADICTION",
    "subject": "medication_dose_conflict",
    "detail": "Metformin is 500 mg twice daily in the case and 850 mg twice daily in the chart."
    " — sources case_history and patient360:medication:2 disagree; policy: PROCEED",
    "policy_rule_id": "contradiction_policy:medication_dose_conflict",
}
SELF = {
    "rule_kind": "FACT_INTERNALLY_INCONSISTENT_SOURCE",
    "subject": "laterality",
    "detail": "patient360:context:prior_plan_versions disagrees with itself; disclosed for reconciliation, not held",
    "policy_rule_id": "internal_source_inconsistency",
}
QUOTE = {"kind": "fact_source_quote_aligned", "detail": "1 quotation realigned"}


def _disclosures(*findings):
    original = CandidatePipeline._gate

    def gate(self, assessment, source_ids):
        result = original(self, assessment, source_ids)
        # Supply the already-PROCEED policy findings at their actual origin,
        # before authoring/verifying their selected-language presentation.
        result.findings.extend(Finding(**row) for row in findings if row.get("rule_kind"))
        return result

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(CandidatePipeline, "_gate", gate)
        outcome = _run(SchemaDrivenProvider(hooks=dict(candidate_hooks.HOOKS)))
    assert outcome.disposition == "PROCEED"
    return to_generation_outcome(outcome, "en").safety_meta["clinical_gap_disclosures"]


def test_a_contradiction_graded_proceed_is_shown_on_the_plan():
    (row,) = _disclosures(DOSE)
    assert row["text"].startswith("medication_dose_conflict: Metformin is 500 mg")
    assert "patient360:medication:2" in row["text"]
    # The grade is how it got here, not something the doctor has to act on.
    assert "policy:" not in row["text"]


def test_a_record_that_disagrees_with_itself_is_shown_too():
    """It was 'disclosed for reconciliation' by name and shown nowhere."""
    assert len(_disclosures(SELF)) == 1


def test_pipeline_bookkeeping_is_not_a_clinical_disclosure():
    assert _disclosures(QUOTE) == []
