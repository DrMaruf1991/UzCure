"""Prescription identity closure must precede every Doctor-facing ledger."""
import pytest

from app.features.plan_generation.application.candidate_runner import c4_findings
from tests.bench import candidate_hooks
from tests.unit.test_october_policy_execution import run


ROW = "medication_schedule.0"
IDENTITY = ROW + ".medication"


def _run_case(mode, monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)

    def author(req, value):
        value = candidate_hooks.author(req, value)
        value["plan"]["medication_schedule"] = [
            {"medication": "непереведённое название" if mode == "script_identity" else "synthetic record A",
             "dose": "10 mg", "frequency": "daily",
             "instructions": "непереведённое указание" if mode == "script_orphan" else "",
             "time": "", "duration": "", "dose_times": [], "notes": "", "evidence_pmids": []},
            {"medication": "synthetic record B", "dose": "20 mg", "frequency": "nightly",
             "instructions": "", "time": "", "duration": "", "dose_times": [],
             "notes": "", "evidence_pmids": []},
        ]
        return value

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            path = row["claim_path"]
            if mode == "contradicted" and path == IDENTITY:
                row.update(verdict="CONTRADICTED", reason_codes=["CONTRADICTED"], repairable=False)
            if mode in {"missing_identity", "missing_identity_neighbor", "soft_identity", "soft_row"} and path == ROW:
                row.update(verdict="INSUFFICIENT_INFORMATION", reason_codes=["CURRENT_USE_UNCLEAR"], repairable=False)
            if mode in {"soft_identity", "soft_identity_only"} and path == IDENTITY:
                row.update(verdict="INSUFFICIENT_INFORMATION", reason_codes=["RECONCILE_NAME"], repairable=False)
            if mode == "missing_identity_neighbor" and path == "medication_schedule.1":
                row.update(verdict="INSUFFICIENT_INFORMATION", reason_codes=["CURRENT_USE_UNCLEAR"], repairable=False)
        if mode in {"missing_identity", "missing_identity_neighbor", "script_orphan"}:
            value["verdicts"] = [row for row in value["verdicts"] if row["claim_path"] != IDENTITY]
        return value

    outcome, _, _ = run(hooks={"author_grounded_rehabilitation_plan": author,
                             "verify_complete_artifact": verify})
    assert outcome.disposition == "PROCEED", outcome.failure
    assert outcome.physical_calls == 3 and len(outcome.logical_stages) == 3
    assert not outcome.repair_used
    return outcome


@pytest.mark.parametrize("mode", ["contradicted", "missing_identity", "script_orphan"])
def test_removed_prescription_has_one_truthful_closure_across_body_and_ledgers(mode, monkeypatch):
    outcome = _run_case(mode, monkeypatch)
    assert [r["medication"] for r in outcome.artifact["plan"]["medication_schedule"]] == ["synthetic record B"]
    assert ROW in outcome.withheld_paths
    assert ROW in outcome.artifact["withheld"]
    assert outcome.withheld_reasons[ROW] == "closure:IDENTITY_WITHHELD"
    assert {"kind": "content_withheld", "path": ROW} in outcome.availability_notices
    assert not any(
        p == ROW or p.startswith(ROW + ".")
        for f in outcome.findings if f.get("kind") == "clinical_proposal_awaiting_doctor"
        for p in f.get("paths", [])
    )
    assert not any(
        p == ROW or p.startswith(ROW + ".")
        for f in outcome.findings for p in f.get("doctor_writes", [])
    )
    assert any(ROW in f.get("paths", []) for f in outcome.findings
               if f.get("kind") == "medication_identity_withheld")
    closure = next(f for f in c4_findings(outcome.findings, "en")
                   if f.code == "MEDICATION_IDENTITY_WITHHELD")
    assert closure.subject == "synthetic record A"
    assert closure.detail.startswith("The entire medication record")
    assert not any(f.code == "CLINICAL_PROPOSAL_AWAITING_DOCTOR" and f.claim_path is None
                   for f in c4_findings(outcome.findings, "en"))


@pytest.mark.parametrize("mode", ["soft_identity", "soft_identity_only", "soft_row"])
def test_reviewable_identity_and_row_remain_real_doctor_proposals(mode, monkeypatch):
    outcome = _run_case(mode, monkeypatch)
    assert len(outcome.artifact["plan"]["medication_schedule"]) == 2
    review_path = IDENTITY if mode == "soft_identity_only" else ROW
    assert review_path in outcome.artifact["doctor_review_proposals"]
    assert outcome.artifact["doctor_review_proposals"][review_path]["verified"] is False
    assert ROW not in outcome.withheld_paths
    assert not any(row.get("path") == ROW for row in outcome.availability_notices)
    if mode == "soft_identity":
        assert IDENTITY in outcome.artifact["doctor_review_proposals"]


def test_medication_name_is_not_a_localized_prose_script_failure(monkeypatch):
    outcome = _run_case("script_identity", monkeypatch)
    assert outcome.artifact["plan"]["medication_schedule"][0]["medication"] == "непереведённое название"
    assert not any(IDENTITY in f.get("doctor_writes", []) for f in outcome.findings)


def test_neighbor_proposal_tracks_delivered_index_after_identity_closure(monkeypatch):
    outcome = _run_case("missing_identity_neighbor", monkeypatch)
    assert len(outcome.artifact["plan"]["medication_schedule"]) == 1
    proposal = outcome.artifact["doctor_review_proposals"][ROW]
    assert proposal["original_path"] == "medication_schedule.1"
    assert not proposal["verified"]
    findings = [f for f in c4_findings(outcome.findings, "en")
                if f.code == "CLINICAL_PROPOSAL_AWAITING_DOCTOR"]
    assert len(findings) == 1
    assert findings[0].claim_path == ROW
    assert "synthetic record B" in findings[0].subject


@pytest.mark.parametrize("language,prefix", [
    ("en", "The entire medication record"),
    ("ru", "Вся запись о лекарстве"),
    ("uz", "Dori nomi tasdiqlanmagani"),
    ("uz-cyrl", "Дори номи тасдиқланмагани"),
])
def test_dependency_closure_is_localized_at_c4_and_stored_doctor_projection(language, prefix):
    from app.features.plan_generation.application.review_localization import localized_review_result

    finding = {"kind": "medication_identity_withheld", "dependency_closure": True,
               "detail": "operator English detail", "paths": [ROW],
               "subjects": {ROW: {"text": "original medication quote", "source": "plan"}}}
    rows = c4_findings([finding], language)
    assert rows[0].detail.startswith(prefix)
    projected = localized_review_result({"output_language": language,
                                        "findings": [rows[0].model_dump()]})
    assert projected["findings"][0]["detail"].startswith(prefix)
    assert projected["findings"][0]["detail_language"] == language
    # C7 (Fable audit 6/7): a non-English reader's subject is re-read from the body that reader is shown; this
    # read carries no body (the row was withheld), so it is blank there, never the English master's words.
    assert projected["findings"][0]["subject"] == ("original medication quote" if language == "en" else "")
    assert projected["findings"][0]["claim_path"] == ROW
