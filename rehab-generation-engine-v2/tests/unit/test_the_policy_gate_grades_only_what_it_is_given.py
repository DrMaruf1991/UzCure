"""C8-4: the policy engine's citation and registry checks received empty lists.

`policy.engine.evaluate` took statements, exercises, evidence ids, PMIDs, fact
ids, registry ids and derivation-rule ids, each defaulting to an empty tuple,
and graded EVIDENCE_NOT_VERIFIED / REGISTRY_ID_INVALID from them. Its only
production caller, the layer-1 gate (pipeline/admission.AdmissionMixin._gate),
runs BEFORE retrieval and authoring and passed none of them: both checks graded
empty lists on every job and could never find anything, while the engine's
docstring promised "a citation is only accepted when the id and the PMID are
both in the pack". The checks that do run on real inputs are the admission's,
per claim (`_admit_statements`), and the per-exercise registry withholding
(V2-N1). This file holds both halves: the gate is offered no input it cannot
have, and an invented citation is still refused where the citation exists.
"""

from __future__ import annotations

import inspect
from types import SimpleNamespace

from app.features.plan_generation.application.pipeline.admission import AdmissionMixin
from app.features.plan_generation.application.ports import EvidenceArticle
from app.features.plan_generation.policy import engine as policy_engine
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from app.features.plan_generation.policy.bundle import bundle_from_payload


def test_every_input_the_gate_can_be_graded_on_is_one_the_gate_supplies(monkeypatch):
    seen: dict[str, object] = {}
    real = policy_engine.evaluate

    def spy(bundle, **kwargs):
        seen.update(kwargs)
        return real(bundle, **kwargs)

    monkeypatch.setattr(policy_engine, "evaluate", spy)

    class Gate(AdmissionMixin):
        _policy = bundle_from_payload(BENCH_POLICY_PAYLOAD)
        _provider = "bench"

    Gate()._gate({"facts": [], "acute_findings": [], "field_classifications": []}, ["case_history"])

    accepted = {
        name
        for name, parameter in inspect.signature(real).parameters.items()
        if parameter.kind is inspect.Parameter.KEYWORD_ONLY
    }
    never_supplied = sorted(accepted - set(seen))
    assert never_supplied == [], (
        f"policy_engine.evaluate grades inputs its only production caller never passes: {never_supplied}"
    )


def test_an_invented_citation_is_refused_where_citations_exist():
    """The real authority, on real inputs: an invented PMID, registry id or fact id
    is withheld per claim; a cited member is kept."""
    pack = [EvidenceArticle(pmid="12345678", title="t", journal="j", year="2020", url="u")]
    # Admission reads a candidate's id only.
    candidates = [SimpleNamespace(exercise_id="R1")]
    statements = [
        {"claim_path": "a", "provenance": {"channel": "GENERAL_EVIDENCE", "pmid": "12345678"}},
        {"claim_path": "b", "provenance": {"channel": "GENERAL_EVIDENCE", "pmid": "99999999"}},
        {"claim_path": "c", "provenance": {"channel": "REGISTRY", "registry_id": "R1"}},
        {"claim_path": "d", "provenance": {"channel": "REGISTRY", "registry_id": "NOPE"}},
        {"claim_path": "e", "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": "f-9"}},
        {"claim_path": "f", "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": "f-1"}},
        {"claim_path": "g", "provenance": {"channel": "GENERAL_EVIDENCE"}},
    ]
    kept, withheld, _ = AdmissionMixin()._admit_statements(
        statements, pack, candidates, patient_fact_ids={"f-1"}
    )
    assert [s["claim_path"] for s in kept] == ["a", "c", "f"]
    assert withheld == [
        ("b", "EVIDENCE_NOT_VERIFIED"),
        ("d", "REGISTRY_ID_INVALID"),
        ("e", "PATIENT_FACT_ID_INVALID"),
        ("g", "EVIDENCE_NOT_VERIFIED"),
    ]


def test_literature_attached_to_a_non_evidence_channel_is_refused():
    """The rule only the never-fed engine check held: a patient fact (or a
    registry row) does not become supported by attaching a PMID to it."""
    pack = [EvidenceArticle(pmid="12345678", title="t", journal="j", year="2020", url="u")]
    statements = [
        {"claim_path": "f", "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": "f-1",
                                           "pmid": "12345678"}},
        {"claim_path": "r", "provenance": {"channel": "REGISTRY", "registry_id": "R1",
                                           "evidence_id": "12345678"}},
    ]
    kept, withheld, _ = AdmissionMixin()._admit_statements(
        statements, pack, [SimpleNamespace(exercise_id="R1")], patient_fact_ids={"f-1"}
    )
    assert kept == []
    assert withheld == [("f", "EVIDENCE_NOT_VERIFIED"), ("r", "EVIDENCE_NOT_VERIFIED")]
