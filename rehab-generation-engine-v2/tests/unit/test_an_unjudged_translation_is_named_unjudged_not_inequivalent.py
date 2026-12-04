"""F3 (staging en job 00a30058, 2026-10-16): the verifier returned no
`presentation_fidelity` rows, every translated sentence of ru/uz/uz-cyrl was
refused as "semantic_fidelity_not_verified", and nothing told the doctor the
check had not covered them.

Unjudged stays unverified (fail closed, unchanged). The job now names the
fact: `outcome.presentation_fidelity_unjudged` lists the texts, and a
DOCTOR_ATTENTION finding (`presentation_fidelity_unjudged`, localized in four
languages) states how many presented texts received no judgement.
"""

from __future__ import annotations

from tests.unit.e4_case_harness import run
from tests.unit.test_orchestrator_registry_first_end_to_end import _PubMedTransport, _ledger_schema  # noqa: F401
from app.features.plan_generation.application.plan_presentations import PRESENTATION_FIDELITY_UNJUDGED
from app.features.plan_generation.application.review_localization import _TEXT


def test_a_verifier_answer_without_fidelity_rows_is_named_to_the_doctor():
    def without_fidelity(value, req, state):
        if req.generation_stage == "verify_complete_artifact":
            value.pop("presentation_fidelity", None)
        return value

    outcome = run("f3-unjudged", presentation=True, verify_edit=without_fidelity)[0]
    assert outcome.presentation_texts, "the bench plan presents translated texts"
    assert outcome.presentation_fidelity_unjudged, "every presented text is unjudged"
    # Every text the verifier was asked about is unjudged (texts it is not
    # asked about, e.g. stored registry texts, are judged elsewhere).
    assert set(outcome.presentation_fidelity_unjudged) <= set(outcome.presentation_texts)
    assert set(outcome.presentation_fidelity_unjudged) == set(outcome.presentation_fidelity)
    # Fail closed: nothing unjudged is verified.
    assert all(not any(row.values()) for row in outcome.presentation_fidelity.values())
    finding = next(f for f in outcome.findings if f.get("kind") == PRESENTATION_FIDELITY_UNJUDGED)
    assert finding["outcome"] == "DOCTOR_ATTENTION"
    assert finding["unjudged_texts"] == len(outcome.presentation_fidelity_unjudged) > 0
    assert finding["presented_texts"] >= finding["unjudged_texts"]


def test_a_judged_answer_records_nothing_unjudged():
    outcome = run("f3-judged", presentation=True)[0]
    assert outcome.presentation_fidelity_unjudged == []
    assert not any(f.get("kind") == PRESENTATION_FIDELITY_UNJUDGED for f in outcome.findings)


def test_the_finding_has_its_four_sentences():
    sentences = _TEXT[PRESENTATION_FIDELITY_UNJUDGED.upper()]
    assert len(sentences) == 4 and all(isinstance(s, str) and len(s) > 40 for s in sentences)
