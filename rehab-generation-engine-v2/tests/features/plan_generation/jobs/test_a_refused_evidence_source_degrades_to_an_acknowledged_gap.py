"""A refused or unavailable external evidence source never denies the patient a plan.

Representative source-grant refusal regression. The source, drug and grant
state below are synthetic; they do not identify the root cause of a live job.

Hermetic replay through the real worker, real three-call pipeline, real
checkpoint, real write-ahead call ledger and real waits over SQLite; the
provider is the offline schema double, the clock virtual. The evidence source
is the REAL label path (PubMedEvidenceRetriever._label_articles over an
openFDA adapter) beside a fixed literature pack; only the label source's
answer is scripted: refused as the permission repository refuses it, granted,
or down.

What must hold:
  refused  -> a plan (never a hold, never a wait), with an explicit gap for the
             medication-precautions domain (source openfda_drug_label, reason
             permission_required, affected item apixaban, clinician
             verification required) on the canonical plan, the signed artifact
             and the evidence ledger; Calls 2 and 3 are told; the doctor sees
             the gap as a disclosed record and may acknowledge it (it no
             longer refuses approval: minimum safety layer, 2026-10-11);
  granted  -> a plan with no gap;
  down     -> a plan with a source_unavailable gap;
  provider -> a dispatched provider outage stops as a technical draft, without retry;
  every run makes at most THREE physical paid calls.
"""

from __future__ import annotations

import json

from app.features.plan_generation.jobs.ai_service_wait import WAIT_EVENT
from tests.features.plan_generation.jobs import test_an_ai_service_outage_waits_and_resumes as outage

DRUG = "apixaban"


def _refusal():
    """What SourcePermissionRepository._current_decision raises with zero grants."""
    from app.features.plan_generation.infrastructure import source_permission_repo as repo

    kind = getattr(repo, "SourceUseRefused", repo.PermissionAuthorityError)
    return kind("Source use unavailable: NO_ACTIVE_GRANT", reasons=("NO_ACTIVE_GRANT",),
                source="openfda/drug-label-search")


class LabelSource:
    """The openFDA adapter behind its permission check: refused, granted or down."""

    def __init__(self, mode: str):
        from app.features.plan_generation.infrastructure.drug_label_source import OpenFDADrugLabelSource

        self.mode, self.lookups = mode, 0

        async def transport(url, params):
            if mode == "down":
                raise ConnectionError("openFDA unreachable")
            return 200, {"results": [{
                "set_id": "0b1c2d3e-0000-4000-8000-0000000000aa", "version": "4",
                "effective_time": "20260101",
                "warnings_and_cautions": ["Label section text for the fixture medicine."],
            }]}

        self._inner = OpenFDADrugLabelSource(transport)

    async def lookup(self, drugs):
        self.lookups += 1
        if self.mode == "refused":
            raise _refusal()
        return await self._inner.lookup(drugs)


def _evidence(mode: str):
    from app.features.plan_generation.infrastructure.evidence_retriever import PubMedEvidenceRetriever
    from tests.bench.fixtures import BenchEvidence

    labels = LabelSource(mode)

    class LiteratureAndLabels(BenchEvidence):
        """A fixed literature answer, then the medicine's label through the real label path."""

        def __init__(self):
            super().__init__()
            self.labels = labels
            self._labels = PubMedEvidenceRetriever(label_source=labels)

        @property
        def query_audit(self):
            return self._labels.query_audit

        async def retrieve(self, query):
            literature = await super().retrieve(query)
            return [*await self._labels._label_articles(query), *literature]

    return LiteratureAndLabels()


def _assess_with_medication(hooks: dict) -> dict:
    """The bench assessment, with the case's anticoagulant as a relevant medication-precautions question."""
    original = hooks["assess_patient_context"]

    def assess(req, value):
        value = original(req, value)
        if not isinstance(value, dict):
            return value
        for row in value.get("safety_domain_relevance") or []:
            if row.get("safety_domain") == "medication_precautions":
                row.update(relevant=True, reason="the case names an anticoagulant")
        for query in value.get("evidence_queries") or []:
            if query.get("query_id") == "q-drug":
                query.update(drugs=[DRUG], safety_domain="medication_precautions", status="REQUIRED")
        return value

    return {**hooks, "assess_patient_context": assess}


def _wire(monkeypatch, tmp_path, mode: str, **leaf_kw):
    from tests.bench import candidate_hooks
    from app.features.plan_generation.jobs import worker

    monkeypatch.setattr(candidate_hooks, "HOOKS", _assess_with_medication(dict(candidate_hooks.HOOKS)))
    db, leaf, clock = outage.wire(monkeypatch, tmp_path, **leaf_kw)
    evidence = _evidence(mode)
    monkeypatch.setattr(worker, "build_evidence_retriever", lambda *a, **k: evidence)
    # Every request the provider leaf received, to read what Calls 2 and 3 were told.
    leaf.requests, answer = [], leaf.call_with_tool

    async def recorded(req):
        leaf.requests.append(req)
        return await answer(req)

    leaf.call_with_tool = recorded
    return db, leaf, clock, evidence


async def _settle(db, clock, job_id: str):
    from datetime import datetime

    attempts = 0
    while attempts < 8:
        await outage.attempt(job_id)
        attempts += 1
        snapshot = outage.state(db.factory, job_id)
        if snapshot.status != "queued":
            return snapshot, attempts
        meta = [e for e in snapshot.events if e[0] == WAIT_EVENT][-1][2]
        due = datetime.fromisoformat(meta["retry_at"])
        clock.now = max(clock.now, clock.now + (due - clock.wall()).total_seconds())
    raise AssertionError(f"job {job_id} never settled: {outage.state(db.factory, job_id).events}")


def _physical_calls(snapshot) -> list:
    return [call for call in snapshot.calls if call[1] != "replayed"]


def _requests(leaf, stage: str) -> list[dict]:
    return [json.loads(r.user_message) for r in leaf.requests if str(r.generation_stage) == stage]


async def test_a_refused_drug_label_yields_a_plan_with_an_acknowledged_gap(monkeypatch, tmp_path):
    db, leaf, clock, evidence = _wire(monkeypatch, tmp_path, "refused")
    outage.seed(db.factory, "refused-label")
    final, attempts = await _settle(db, clock, "refused-label")

    # A plan, at once: no hold, no wait, never failed (RED on c68b21b: held
    # SOURCE_PERMISSION_REQUIRED at retrieve_evidence, waited, drafted).
    outage.assert_never_failed(final)
    assert attempts == 1, final.events
    assert not [e for e in final.events if e[0] == WAIT_EVENT], final.events
    result = final.result
    artifact = result["__meta"]["artifact"]
    assert artifact.get("draft") is None, artifact.get("draft")
    assert result["phases"], "the plan was not generated"

    # The refusal was decided once: never asked again inside the job.
    assert evidence.labels.lookups == 1

    # EXACTLY the three clinical calls, nothing more.
    stages = [stage for stage, _ in final.calls]
    assert stages == list(outage.CALL_STAGES), final.calls
    assert len(_physical_calls(final)) <= 3

    # The explicit gap on the signed artifact and on the canonical plan.
    [gap] = [g for g in artifact["evidence_gaps"] if g["source"] == "openfda_drug_label"]
    assert gap["domain"] == "medication_precautions"
    assert gap["reason"] == "permission_required"
    assert gap["affected_items"] == [DRUG]
    assert gap["clinician_verification_required"] is True
    assert gap["permission"]["reasons"] == ["NO_ACTIVE_GRANT"]
    [delivered] = [g for g in result["evidence_gaps"] if g["gap_id"] == gap["gap_id"]]
    assert delivered["finding_id"] and delivered["finding_code"] == "EXTERNAL_EVIDENCE_GAP"
    [finding] = [f for f in result["findings"] if f["finding_id"] == delivered["finding_id"]]
    assert finding["outcome"] == "DOCTOR_ATTENTION" and finding["subject"] == DRUG
    assert "Clinician must verify" in finding["detail"] and "openFDA" in finding["detail"]
    assert artifact["requires_verification_findings_review"] is True

    # Calls 2 and 3 were told which evidence is missing (no extra call).
    from app.features.plan_generation.application.evidence_gaps import model_view

    told = model_view([gap])
    author = _requests(leaf, "author_grounded_rehabilitation_plan")
    verify = _requests(leaf, "verify_complete_artifact")
    assert author and all(told[0] in body.get("evidence_gaps", []) for body in author)
    assert verify and all(told[0] in body["shared_context"].get("evidence_gaps", []) for body in verify)

    # REWRITTEN 2026-10-11 (root G-A, owner rule: minimum safety layer): the
    # gap is disclosed to the doctor as a record (gate `record`) and an
    # acknowledgement of it is recorded; it no longer refuses approval by
    # itself (as a required decision through the plan-level flag, any gap made
    # every finding a blocker: staging hip 092c21f0, 21 blocking tasks).
    from app.features.plan_generation.domain.findings import reconcile_dispositions

    assert finding["gate"] == "record"
    others = [{"finding_id": f["finding_id"], "disposition": "acknowledged"}
              for f in result["findings"] if f["finding_id"] != delivered["finding_id"]]
    reconcile_dispositions(result, others)
    decided = reconcile_dispositions(
        result, [*others, {"finding_id": delivered["finding_id"], "disposition": "acknowledged"}])
    assert delivered["finding_id"] in {d["finding_id"] for d in decided}


async def test_a_granted_drug_label_yields_a_plan_with_no_gap(monkeypatch, tmp_path):
    db, leaf, clock, evidence = _wire(monkeypatch, tmp_path, "granted")
    outage.seed(db.factory, "granted-label")
    final, attempts = await _settle(db, clock, "granted-label")
    outage.assert_never_failed(final)
    assert attempts == 1
    result = final.result
    artifact = result["__meta"]["artifact"]
    assert artifact.get("draft") is None and result["phases"]
    assert artifact["evidence_gaps"] == [] and result.get("evidence_gaps", []) == []
    assert not [f for f in result["findings"] if f["code"] == "EXTERNAL_EVIDENCE_GAP"]
    assert all("evidence_gaps" not in body for body in _requests(leaf, "author_grounded_rehabilitation_plan"))
    assert [stage for stage, _ in final.calls] == list(outage.CALL_STAGES)
    assert len(_physical_calls(final)) <= 3


async def test_an_unreachable_drug_label_source_is_a_source_unavailable_gap(monkeypatch, tmp_path):
    db, leaf, clock, evidence = _wire(monkeypatch, tmp_path, "down")
    outage.seed(db.factory, "down-label")
    final, attempts = await _settle(db, clock, "down-label")
    outage.assert_never_failed(final)
    assert attempts == 1
    artifact = final.result["__meta"]["artifact"]
    assert artifact.get("draft") is None and final.result["phases"]
    [gap] = [g for g in artifact["evidence_gaps"] if g["source"] == "openfda_drug_label"]
    assert (gap["reason"], gap["affected_items"]) == ("source_unavailable", [DRUG])
    assert len(_physical_calls(final)) <= 3


async def test_a_dispatched_provider_failure_stops_without_a_paid_retry(monkeypatch, tmp_path):
    db, leaf, clock, evidence = _wire(monkeypatch, tmp_path, "refused", stage="assess_patient_context", down=1)
    outage.seed(db.factory, "provider-down")
    await outage.attempt("provider-down")
    snapshot = outage.state(db.factory, "provider-down")
    outage.assert_never_failed(snapshot)
    assert snapshot.status == "succeeded"
    assert not [e for e in snapshot.events if e[0] == WAIT_EVENT]
    assert snapshot.result['verdict'] == 'technical_interruption'
    assert snapshot.result['__meta']['safety']['doctor_draft']['outcome'] == 'stopped_technical'  # v1218 vocabulary (S2)
    assert evidence.labels.lookups == 0
    assert len(_physical_calls(snapshot)) == 1
