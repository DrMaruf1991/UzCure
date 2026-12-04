"""Final removal disclosures distinguish body content from supporting statements."""
from __future__ import annotations

import asyncio
import copy

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline, _RunState
from app.features.plan_generation.application.candidate_runner import c4_findings
from app.features.plan_generation.application.claim_provenance_projection import removed_plan_units
from app.features.plan_generation.application.pipeline.outcome import CandidateOutcome
from app.features.plan_generation.application.pipeline.plan_metadata import timeline_inputs
from app.features.plan_generation.application.review_localization import (
    finding_detail,
    localized_review_result,
)
from app.features.plan_generation.policy.execution_contract import ExecutionContract

CONTENT = "safety_alerts.0"
STATEMENT = "statements.test_disclosure"
PROPOSAL = "goals.0"
STATEMENT_KEY = "finding.UNVERIFIED_STATEMENTS_WITHHELD"
TEXT = {
    "en": "These supporting statements were not confirmed by verification and were omitted. Review them before approval.",
    "ru": "Эти обосновывающие утверждения не подтверждены проверкой и не включены. Проверьте их перед утверждением.",
    "uz": "Bu asoslovchi bayonotlar tekshiruvda tasdiqlanmadi va kiritilmadi. Tasdiqlashdan oldin ularni tekshiring.",
    "uz-cyrl": "Бу асословчи баёнотлар текширувда тасдиқланмади ва киритилмади. Тасдиқлашдан олдин уларни текширинг.",
}


def _finding(paths):
    return {"kind": "unverified_claims_withheld", "outcome": "PROCEED", "paths": paths,
            "detail": "Rejected claims were withheld from the plan.",
            "subjects": {path: {"text": "Test subject", "source": "plan"} for path in paths}}


def _settle(paths, content, *, proposals=False):
    plan = {"safety_alerts": [{"alert": "Test concern", "severity": "low"}],
            "goals": [{"goal": "Test outcome"}]}
    original = [_finding(paths)]
    outcome = CandidateOutcome(disposition="PROCEED", artifact=None,
        findings=copy.deepcopy(original), withheld_paths=list(paths))
    outcome.timeline = {"paths": [], "reasons": {}}
    run = _RunState(authored={"plan": plan}, authored_safety=copy.deepcopy(plan),
        closure_only_rows=set(), content_withheld=set(content),
        derived_timeline_inputs=timeline_inputs(plan), outcome=outcome,
        removed_plan_units=removed_plan_units, kept=[], assessment={"facts": []}, withheld=[],
        verdicts=[{"claim_path": PROPOSAL, "verdict": "INSUFFICIENT_INFORMATION", "reason_codes": []}]
                 if proposals else [])
    pipe = CandidatePipeline.__new__(CandidatePipeline)
    pipe._execution = ExecutionContract(doctor_proposals=proposals, repair_operations=0)
    assert asyncio.run(pipe._settle_doctor_items(run)) is None
    return run, outcome, original


@pytest.mark.parametrize("paths,content", [([CONTENT], {CONTENT}), ([STATEMENT], set()),
                                         ([CONTENT, STATEMENT], {CONTENT})])
def test_final_reconciliation_partitions_disclosures_without_changing_clinical_decisions(paths, content):
    run, outcome, original = _settle(paths, content)
    rows = [row for row in outcome.findings if row["kind"] == "unverified_claims_withheld"]
    assert run.content_withheld == content and outcome.withheld_paths == paths
    assert {path for row in rows for path in row["paths"]} == set(paths)
    assert len(rows) == int(bool(content)) + int(any(path not in content for path in paths))
    for row in rows:
        expected = "content" if set(row["paths"]) <= content else "statement"
        assert row.get("withholding_scope") == expected
        assert set(row["subjects"]) == set(row["paths"])
        assert row["outcome"] == "PROCEED"
        if expected == "statement":
            assert "withheld from the plan" not in row["detail"]
            assert "were withheld:" not in row["detail"]
    before = {row.finding_id: (row.code, row.claim_path, row.gate, row.concern, row.outcome)
              for row in c4_findings(original)}
    after = {row.finding_id: (row.code, row.claim_path, row.gate, row.concern, row.outcome)
             for row in c4_findings(rows)}
    assert after == before, "each per-path approval decision retains its exact identity and grade"


def test_a_restored_doctor_proposal_keeps_its_review_and_leaves_removal_disclosures():
    run, outcome, _ = _settle([CONTENT, STATEMENT, PROPOSAL], {CONTENT, PROPOSAL}, proposals=True)
    assert PROPOSAL in run.doctor_proposals and PROPOSAL not in run.content_withheld
    assert PROPOSAL not in outcome.withheld_paths
    assert any(row["kind"] == "clinical_proposal_awaiting_doctor" and PROPOSAL in row["paths"]
               for row in outcome.findings)
    assert all(PROPOSAL not in row["paths"] for row in outcome.findings
               if row["kind"] == "unverified_claims_withheld")
    assert run.content_withheld == {CONTENT}


@pytest.mark.parametrize("language", TEXT)
def test_statement_scope_survives_serialization_and_reader_language_without_new_identity(language):
    _, outcome, original = _settle([CONTENT, STATEMENT], {CONTENT})
    rows = c4_findings(outcome.findings, target_language=language)
    statement = next(row for row in rows if row.claim_path == STATEMENT)
    content = next(row for row in rows if row.claim_path == CONTENT)
    assert statement.message_key == STATEMENT_KEY and statement.detail == TEXT[language]
    assert content.message_key == "finding.UNVERIFIED_CLAIMS_WITHHELD"
    assert statement.finding_id == next(row.finding_id for row in c4_findings(original)
                                        if row.claim_path == STATEMENT)
    stored = {"output_language": "en", "findings": [row.model_dump() for row in rows]}
    before = copy.deepcopy(stored)
    projected = localized_review_result(stored, language)
    read = next(row for row in projected["findings"] if row["claim_path"] == STATEMENT)
    assert read["detail"] == TEXT[language] and read["message_key"] == STATEMENT_KEY
    assert read["finding_id"] == statement.finding_id and read["code"] == statement.code
    assert stored == before


@pytest.mark.parametrize("scope", [None, "content", "statement ", "unknown", True])
def test_unknown_scope_does_not_relabel_content_disclosures(scope):
    finding = {**_finding([CONTENT]), "withholding_scope": scope}
    row = c4_findings([finding], target_language="en")[0]
    assert row.message_key == "finding.UNVERIFIED_CLAIMS_WITHHELD"
    assert "withheld from the plan" in row.detail


def test_a_statement_message_key_cannot_relabel_a_different_finding_code():
    finding = {"kind": "phase_exercises_awaiting_doctor", "withholding_scope": "statement",
               "message_key": STATEMENT_KEY, "paths": ["phases.0.exercises"]}
    assert finding_detail(finding, "en") != TEXT["en"]
