"""Candidate review decisions must be enforced on the server, not only in UI."""
import pytest

from app.features.plan_generation.domain.findings import DispositionsIncomplete, reconcile_dispositions


def result():
    return {"__meta": {"artifact": {"requires_verification_findings_review": True}},
            "findings": [{"finding_id": "evidence-gap", "code": "EVIDENCE_NOT_VERIFIED",
                          "detail": "This proposal requires Doctor review."}]}


def test_missing_verification_decision_refuses_candidate_approval():
    with pytest.raises(DispositionsIncomplete):
        reconcile_dispositions(result(), [])


@pytest.mark.parametrize("decision", ["acknowledged", "amended"])
def test_explicit_doctor_decision_is_recorded(decision):
    records = reconcile_dispositions(result(), [{"finding_id": "evidence-gap", "disposition": decision}])
    assert records[0]["disposition"] == decision


def test_stopped_review_cannot_be_approved():
    with pytest.raises(DispositionsIncomplete):
        reconcile_dispositions(result(), [{"finding_id": "evidence-gap", "disposition": "stopped"}])


def test_prior_policy_result_keeps_prior_contract():
    old = result()
    old["__meta"] = {}
    assert reconcile_dispositions(old, []) == []


def test_direct_writer_cannot_skip_required_review(monkeypatch):
    from app.features.plan_generation.application.candidate_pipeline import artifact_signature
    from tests.unit.test_the_signed_artifact_is_persisted_once import _artifact, _result, _approve, _Tx

    artifact = _artifact()
    artifact["requires_verification_findings_review"] = True
    artifact["artifact_signature"] = artifact_signature(artifact)
    plan = _result(artifact)
    plan["findings"] = result()["findings"]
    db = _Tx()
    with pytest.raises(DispositionsIncomplete):
        _approve(monkeypatch, plan, db)
    assert db.committed == [] and db.pending == []
    assert db.rollbacks >= 1
