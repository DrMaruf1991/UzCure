"""VERIFY-DATE: a leaf is SUPPORTED only when every assertion in it is, and a derived assertion (an
interval between dates, a claimed discrepancy) only when it recomputes from the recorded values.

STAGING EVIDENCE (ARDS 100cedf4, 2026-10-10; tests/fixtures/staging_20261010_ards_date_claim.json,
live probe staging-probes/VERIFY-DATE): uncertainty.3 told the doctor "The stated 12 days after ICU
discharge also does not reconcile with the recorded 28 September discharge and 6 October
investigation". The case is consistent (discharge 28 September + 12 days = the 10 October
referral; the investigations of 5 and 6 October precede it). The verifier returned SUPPORTED
citing only fact-01, the demographic fact that supports the leaf's OTHER sentence (the sex
conflict). Its contract made that the expected answer: "SUPPORTED when the leaf is consistent with
the Patient's facts ...; return UNSUPPORTED only when nothing in the supplied context supports it".
One supported sentence carried a false one.

The referral date sat on the "Patient:" label line, which source preparation withheld whole
("Patient: [NAME] male, 58 years old [NAME]", accepted_withheld_label_lines): the author lost the
anchor date. Even so, nothing the verifier received showed a discrepancy, so recomputing refutes the
claim; a claim that needs a withheld value is UNSUPPORTED.

The live proof is the probe on a new ARDS generation after deploy (a paid run the coordinator
authorises); this test pins the contract the verifier is given and the recorded failure.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

from app.features.plan_generation.application.llm_functions import (
    FUNCTION_CONTRACTS,
    LLMFunction,
)

REPO = Path(__file__).resolve().parents[2]
RECORD = json.loads((REPO / "tests/fixtures/staging_20261010_ards_date_claim.json").read_text(encoding="utf-8"))


def _prompt() -> str:
    return " ".join(FUNCTION_CONTRACTS[LLMFunction.VERIFY_COMPLETE_ARTIFACT].system_prompt.split())


def test_the_recorded_discrepancy_is_false_and_was_verified_on_the_other_sentences_fact():
    (verdict,) = RECORD["verdict"]
    assert verdict["verdict"] == "SUPPORTED"
    assert [s for s in verdict["source_ids"] if s.startswith("fact-")] == ["fact-01"]
    assert "male" in RECORD["fact_01"][0]["source_quote"]  # fact-01 is the sex, not a date
    assert "does not reconcile" in RECORD["leaf"]
    # the recorded values reconcile: 28 September + 12 days is the 10 October referral date
    assert date(2026, 9, 28) + timedelta(days=12) == date(2026, 10, 10)
    assert "10 October 2026" in RECORD["case_lines_as_written"]["3"]
    assert "10 October" not in RECORD["case_lines_as_sent"]["3"]  # the anchor date was withheld
    assert all(d in RECORD["case_lines_as_sent"]["6"] for d in ("12 days", "28 September 2026"))


def test_the_verifier_judges_every_assertion_of_a_leaf():
    text = _prompt()
    assert "return UNSUPPORTED only when nothing in the supplied context supports it" not in text
    assert "SUPPORTED when EVERY assertion the leaf makes" in text
    assert "when one of its assertions is supported and another is not, it is not SUPPORTED" in text


def test_the_verifier_recomputes_derived_assertions():
    text = _prompt()
    assert "A DERIVED ASSERTION" in text
    assert "is SUPPORTED only when you recompute it from the values the sources record" in text
    assert "a discrepancy the recorded values do not show is CONTRADICTED" in text
    assert "whose values the sources do not hold (a withheld [NAME] or [DATE] span) is UNSUPPORTED" in text
