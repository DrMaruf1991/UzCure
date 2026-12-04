"""Disclosure reachability and trusted edit provenance, without policy bypass."""
import asyncio
from copy import deepcopy
from tests.bench import candidate_hooks


def test_october_repair_is_unreachable_even_when_a_verdict_requests_it(monkeypatch):
    from tests.unit import test_october_policy_execution as october
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    monkeypatch.setattr(october, "CASE", october.CASE + "\nBemor: ambiguous source text")
    async def forbidden(*args, **kwargs):
        raise AssertionError("October must never dispatch bounded repair")
    monkeypatch.setattr(CandidatePipeline, "_repair", forbidden)
    def verify(request, value):
        value = candidate_hooks.verify(request, value)
        for row in value["verdicts"]:
            if row["claim_path"] == "phases.0.goal":
                row.update(verdict="INSUFFICIENT_INFORMATION", reason_codes=["EVIDENCE_NOT_VERIFIED"],
                           repairable=True, repair_instruction="Review supplied support")
        return value
    outcome, _, _ = october.run(hooks={"verify_complete_artifact": verify})
    assert outcome.disposition == "PROCEED", outcome.findings
    assert outcome.source_preparation_redactions
    assert outcome.physical_calls == 3 and not outcome.repair_used


def test_client_edit_cannot_remove_or_replace_server_source_notice():
    from tests.unit.test_doctor_review_survives_public_projection import _stored_public_plan
    from tests.unit.test_a_refused_registry_exercise_is_a_doctor_draft_not_a_lost_plan import _EditRepo, _edit
    from app.features.plan_generation.application.approval_use_case import EditPlanUseCase
    stored = _stored_public_plan()
    notice = [{"code": "SOURCE_PREPARATION_REDACTION", "redactions": [{
        "reason": "ambiguous_patient_descriptor", "clinical_content_may_have_been_withheld": True,
        "source_id": "case_history",
    }]}]
    stored["__meta"].setdefault("safety", {})["source_preparation_notices"] = notice
    repo = _EditRepo(stored)
    forged = deepcopy(stored)
    forged["__meta"]["safety"]["source_preparation_notices"] = []
    asyncio.run(EditPlanUseCase(repo).execute(_edit(forged, repo)))
    assert repo.updated["__meta"]["safety"]["source_preparation_notices"] == notice


def test_october_source_preparation_provenance_is_bound_to_artifact_signature(monkeypatch):
    from tests.unit import test_october_policy_execution as october
    from app.features.plan_generation.application.candidate_pipeline import artifact_signature
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    monkeypatch.setattr(october, "CASE", october.CASE + "\nBemor: 57 yoshli ayol. Jane Smith")
    outcome, _, _ = october.run()
    assert outcome.disposition == "PROCEED", outcome.findings
    assert outcome.physical_calls == 3
    assert outcome.artifact.get("source_preparation_redactions") == outcome.source_preparation_redactions
    original = outcome.artifact["artifact_signature"]
    assert artifact_signature(outcome.artifact) == original
    tampered = deepcopy(outcome.artifact)
    tampered["source_preparation_redactions"] = []
    assert artifact_signature(tampered) != original
