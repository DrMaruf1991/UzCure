"""Two roots of a reconciliation loop that never converged (staging, 2026-09-05).

Chain 853edf65 -> 309f8754 -> d8caa5f2 -> e2c44741: four rounds of
`needs_clinician_input` on golden case 1. Layer 1 re-flagged the diagnosis
"contradiction" the clinician's attested addendum had just settled, and it
flagged a "date" contradiction because the de-identifier had replaced every
clinical date in the case with [DATE] while the addendum carried real dates.
"""
from __future__ import annotations

from app.core.phi_deid import deidentify
from app.features.plan_generation.policy.bundle import bundle_from_payload
from app.features.plan_generation.policy import engine
from tests.bench.candidate import BENCH_POLICY_PAYLOAD


def test_a_conflict_with_the_clinician_addendum_is_disclosed_not_held():
    bundle = bundle_from_payload(BENCH_POLICY_PAYLOAD)
    rows = [
        {
            "kind": "diagnosis",
            "first_source_id": "case_history",
            "second_source_id": "clinical_context_update",
            "detail": "TOAST 1 in the record; neurologist on 01.09 records cardioembolic stroke",
        }
    ]
    findings = engine.evaluate_contradictions(bundle, rows)
    assert [f.rule_kind for f in findings] == ["FACT_SUPERSEDED_BY_CLINICIAN"]
    assert engine.contradiction_disposition(bundle, rows) == "PROCEED"


def test_a_conflict_inside_the_record_itself_still_holds():
    bundle = bundle_from_payload(BENCH_POLICY_PAYLOAD)
    rows = [{"kind": "laterality", "first_source_id": "case_history", "second_source_id": "document:3"}]
    assert engine.contradiction_disposition(bundle, rows) == "HOLD"
    assert engine.evaluate_contradictions(bundle, rows)[0].rule_kind == "FACT_CONTRADICTION"


def test_the_candidate_keeps_clinical_dates_and_still_redacts_identifiers():
    # A labelled name runs to the end of its line, as the redactor documents.
    text = "Name: Aliya Karimova\nStroke onset 03.08.2026. MRN: 1234567. Email a@b.uz. BP 120/80."
    out = deidentify(text, keep_dates=True)
    assert "03.08.2026" in out
    assert "Aliya Karimova" not in out
    assert "1234567" not in out
    assert "a@b.uz" not in out
    assert "120/80" in out
    # The default is unchanged for callers that want dates gone.
    assert "03.08.2026" not in deidentify(text)
