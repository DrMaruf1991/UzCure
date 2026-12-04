"""Candidate review decisions must be enforced on the server, not only in UI.

REWRITTEN 2026-10-11 (root G-A, owner rule: minimum safety layer). The
required review is the gate predicate (domain/review_gate.needs_decision): a
finding the engine graded HOLD/BLOCK. These tests used an ungraded finding made
required by the plan-level flag `requires_verification_findings_review` alone;
that flag is set by any evidence gap and made every finding - PROCEED
bookkeeping included - a required decision (staging hip 092c21f0: 32 of 36
required findings graded PROCEED / DOCTOR_ATTENTION / ungraded). The server
enforcement itself is unchanged: a required decision is still refused when
missing, refused when Stop, and re-checked by the plan writer.
"""
import pytest

from app.features.plan_generation.domain.findings import DispositionsIncomplete, reconcile_dispositions


def result():
    return {"__meta": {"artifact": {"requires_verification_findings_review": True}},
            "findings": [{"finding_id": "evidence-gap", "code": "EVIDENCE_NOT_VERIFIED", "outcome": "HOLD",
                          "detail": "This proposal requires Doctor review."}]}


def test_the_plan_level_flag_alone_makes_no_finding_a_required_decision():
    flagged = result()
    flagged["findings"][0]["outcome"] = "PROCEED"
    assert reconcile_dispositions(flagged, []) == []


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


def test_the_gate_does_not_depend_on_the_policy_flag():
    """A HOLD-graded finding needs a decision whatever the artifact flag says."""
    old = result()
    old["__meta"] = {}
    with pytest.raises(DispositionsIncomplete):
        reconcile_dispositions(old, [])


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
