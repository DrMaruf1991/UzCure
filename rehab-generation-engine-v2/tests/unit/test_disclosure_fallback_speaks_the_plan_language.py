"""Ledger C7-7: the server's own absence sentence is English in every plan
language.

`absence_sentence` (application/disclosure_localization.py:39) wraps the first
call's missing-fact phrase, which Call 1 writes in the plan language, in the
English predicate "is not stated in the case." The live replay corpus
(staging-2026-10-04) carries it on uz-Cyrl jobs ("<Uzbek Cyrillic phrase> is
not stated in the case."). When the verifier does not support the author's
translation, that mixed sentence is what the doctor is asked to confirm.

The predicate is also the author prompt's contract (llm_functions.py names the
English phrase) and the disclosure-id snapshot input, so the fix spans the
pipeline work stream's files: pass target_language into required_disclosures /
disclosures_for_delivery (candidate_pipeline.py:3118) and the author prompt.
Fixed on fix/ledger-prompts-verifier: the predicate is written in the plan
language and the disclosure id still hashes the canonical form.
"""

from __future__ import annotations

import re

import pytest

from app.features.plan_generation.application.disclosure_localization import (
    PREFIX,
    disclosures_for_delivery,
    required_disclosures,
)

_ASSESSMENT = {
    # Set by the pipeline from target_language (candidate_pipeline, C7-7 fix).
    "_disclosure_language": "uz-cyrl",
    "data_quality": {
        "missing_required_facts": ["Жароҳатдан кейинги ҳаракат чекловлари"],
        "blocking_missing_facts": [],
    }
}


def test_an_unverified_disclosure_is_delivered_without_english_server_words():
    # The verifier withheld the author's translation: the server's sentence is
    # delivered instead.
    withheld = {PREFIX + row["disclosure_id"] for row in required_disclosures(_ASSESSMENT)}
    rows, unverified = disclosures_for_delivery(_ASSESSMENT, [], [], withheld=withheld)
    assert unverified and rows[0]["verification"] == "server_source_sentence"
    assert not re.search(r"[A-Za-z]{3,}", rows[0]["text"]), rows[0]["text"]


def test_the_disclosure_id_does_not_depend_on_the_plan_language():
    english = required_disclosures({**_ASSESSMENT, "_disclosure_language": "en"})
    cyrillic = required_disclosures(_ASSESSMENT)
    assert [r["disclosure_id"] for r in english] == [r["disclosure_id"] for r in cyrillic]
    assert english[0]["source_text"].startswith("Not stated in the case: ")
