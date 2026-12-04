"""MED-3: a fact whose quotation elides part of its source line is kept, quoting the whole line.

STAGING EVIDENCE (2026-10-10, engine 8cdc1a6; live probe staging-probes/MED-3):
* Hip 092c21f0: Call 1 quoted the laboratory line as "gemoglobin 94 g/l ... albumin 29 g/l, INR 1,8,
  ... eGFR 38 ..., CRP 38 mg/l". The verbatim check refused it (FACT_SOURCE_QUOTE_INVALID), the
  aligner refused it on its number guard, and the fact was dropped (unverifiable_facts_withheld):
  INR 1.8 and eGFR 38 of a patient on warfarin and enoxaparin left the assessment.
* Stroke bdd24020: "Пароксизмал бўлмачалар фибрилляцияси, CHA2DS2-VASc 6 балл ... HAS-BLED 2 балл."
  dropped the atrial fibrillation fact the same way.

SETTLED (the ledger's UNPROVEN "25-37 case lines dropped per case"): measured on the four recorded
cases against every accepted fact quotation, 6-8 non-empty lines per case carry no fact, and they
are headings, the patient-label line, and lines Call 1 did not extract (ARDS: pantoprazole,
paracetamol and the 5 October laboratory line; TKA: two earlier laboratory panels). Those reach the
author and the verifier as original_sources (E8: the author named the two medicines). The server
DROPPED exactly the two elided facts above; that is the defect fixed here.
"""
from __future__ import annotations

from app.features.plan_generation.application.llm_functions import (
    align_source_quote,
    validate_assessed_fact_source_quotes,
)
from app.features.plan_generation.application.pipeline.assessment import align_assessment_quotes

HIP = (
    "Yondosh kasalliklar:\n"
    "Laborator koʻrsatkichlar (6-kun): gemoglobin 94 g/l (operatsiyadan oldin 118 g/l; qon quyilmagan), "
    "albumin 29 g/l, INR 1,8, natriy 132 mmol/l, kaliy 3,6 mmol/l, kreatinin 124 mkmol/l, eGFR 38 "
    "ml/daq/1,73 m2, 25-OH D vitamini 14 ng/ml, CRP 38 mg/l (2-kunda 112 mg/l).\n"
    "Dori vositalari (hozirgi):\n"
)
HIP_QUOTE = (
    "gemoglobin 94 g/l ... albumin 29 g/l, INR 1,8, natriy 132 mmol/l, kaliy 3,6 mmol/l, kreatinin 124 "
    "mkmol/l, eGFR 38 ml/daq/1,73 m2, 25-OH D vitamini 14 ng/ml, CRP 38 mg/l"
)
STROKE = (
    "Ҳамроҳ касалликлар:\n"
    "Пароксизмал бўлмачалар фибрилляцияси, CHA2DS2-VASc 6 балл (юрак етишмовчилиги, гипертензия, диабет, "
    "инсульт 2 балл, ёш 1 балл). HAS-BLED 2 балл.\n"
)
STROKE_QUOTE = "Пароксизмал бўлмачалар фибрилляцияси, CHA2DS2-VASc 6 балл ... HAS-BLED 2 балл."


def test_the_recorded_elided_quotations_are_restored_to_their_source_line():
    for source, quote in ((HIP, HIP_QUOTE), (STROKE, STROKE_QUOTE)):
        assert validate_assessed_fact_source_quotes([{"source_id": "c", "source_quote": quote}], {"c": source})
        restored = align_source_quote(quote, source)
        assert restored == source.split("\n")[1].replace("ʻ", "'")
        assert validate_assessed_fact_source_quotes([{"source_id": "c", "source_quote": restored}], {"c": source}) == []


def test_the_hip_laboratory_fact_survives_the_assessment_alignment():
    assessment = {"facts": [{"fact_id": "fact-30", "source_id": "case_history", "source_quote": HIP_QUOTE,
                             "value": "INR 1.8, eGFR 38", "category": "diagnostic_result"}]}
    issues = validate_assessed_fact_source_quotes(assessment["facts"], {"case_history": HIP})
    aligned, paths = align_assessment_quotes(assessment, {"case_history": HIP}, issues)
    assert paths == ["facts[0].source_quote"]
    assert "INR 1,8" in aligned["facts"][0]["source_quote"]
    assert aligned["facts"][0]["value"] == "INR 1.8, eGFR 38"  # nothing but the quotation changes
    assert validate_assessed_fact_source_quotes(aligned["facts"], {"case_history": HIP}) == []


def test_an_elision_that_is_not_the_sources_own_words_is_still_refused():
    # a part the source does not hold
    assert align_source_quote("gemoglobin 94 g/l ... INR 2,8", HIP) is None
    # Parts out of order, or on two different lines, used to drop the fact
    # (F1, staging uz job 91da94ab 2026-10-16: a current medication and two
    # more facts were lost that way). Each part is verbatim, so the fact keeps
    # its quotation: the source's own sentences, in the SOURCE's order, joined
    # with an ellipsis when they are not one contiguous span.
    from app.features.plan_generation.application.llm_functions import QUOTE_ELLIPSIS, _normalise_quote

    reordered = align_source_quote("INR 1,8 ... gemoglobin 94 g/l", HIP)
    assert reordered is not None and QUOTE_ELLIPSIS not in reordered
    assert _normalise_quote("gemoglobin 94 g/l") in _normalise_quote(reordered)
    assert _normalise_quote("INR 1,8") in _normalise_quote(reordered)
    two_lines = align_source_quote("Yondosh kasalliklar: ... albumin 29 g/l", HIP)
    assert two_lines is not None and QUOTE_ELLIPSIS in two_lines
    first, second = two_lines.split(QUOTE_ELLIPSIS)
    assert _normalise_quote(first).startswith(_normalise_quote("Yondosh kasalliklar:"))
    assert _normalise_quote("albumin 29 g/l") in _normalise_quote(second)
