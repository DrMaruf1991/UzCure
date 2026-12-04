"""Ledger DPB-1: the safety review never rewrites prose into another script.

It rendered any Latin-dominant text in Cyrillic on an uz-Cyrl plan, English
included ("Патиент репорц чест паин"); an acute concern became unreadable and
was marked converted.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application import safety_review as sr

# ── DPB-1 ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "reason",
    [
        "Patient reports chest pain and dizziness on exertion; urgent review.",
        "Bugun ertalabdan boshlangan chap boldir shishi",
    ],
)
def test_the_safety_review_never_rewrites_prose_into_another_script(reason):
    review = sr.build_safety_review(
        assessment={
            "acute_findings": [
                {"rule_id": "suspected_dvt", "state": "UNCERTAIN", "currency": "CURRENT_UNRESOLVED"}
            ],
            "proposed_disposition": "HOLD",
            "disposition_reason": reason,
        },
        gate_disposition="HOLD",
        target_language="uz-cyrl",
    )
    # The doctor reads the first call's own words, exactly; a wrong-language
    # reason is localized by the source-bound author/verifier calls, never by
    # a letter-substitution guess.
    assert review["reason"] == reason
    assert review["script_converted"] is False


