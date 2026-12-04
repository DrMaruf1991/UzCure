"""An Uzbek-Cyrillic notification is written in one alphabet, not two.

REPRODUCED AGAINST PRODUCTION, NOT THEORISED. Production runs
`myrehab-api:32188c5-p360`, whose source carries `_localized_param_label`:

    "The body template itself is transliterated for Uzbek Cyrillic in render(),
     but parameters are filled later. Returning Latin Uzbek here caused mixed
     script in every surface that renders the persisted notification."

That commit is not an ancestor of main, and the function is the ONE definition
in the running production image that main lacks. Executed on main before the
fix, `plan_requires_review` rendered for uz-Cyrl:

    title  cyrillic=27 latin=5   -> MIXED SCRIPT
    body   cyrillic=45 latin=47  -> MIXED SCRIPT

because `_localize_params` picked the escalation label with

    label_block.get(lang) or label_block.get("uz") or label_block.get("en")

and `_ESCALATION_CODE_LABELS` blocks are authored en/ru/uz only, so `uz-Cyrl`
fell through to Latin Uzbek and was inserted into an already-transliterated
template. `plan_requires_review` is a safety escalation.
"""
import re
import unicodedata

import pytest

from app.services.notification_templates import render

CODES = [{"code": "red_flag", "count": 2}, {"code": "allergy_hit", "count": 1}]


def _scripts(text: str):
    """Script counts over PROSE only.

    An unsubstituted `{patient_name}` is a placeholder, not a word a clinician
    reads, so it is removed before counting. A surviving placeholder is a
    separate defect and has its own test below.
    """
    prose = re.sub(r"\{[^}]*\}", "", text)
    cyr = sum(1 for c in prose if "CYRILLIC" in unicodedata.name(c, ""))
    lat = sum(1 for c in prose if c.isalpha() and "LATIN" in unicodedata.name(c, ""))
    return cyr, lat


def _rendered(lang):
    return render(
        "plan_requires_review",
        lang,
        {"escalation_codes": [dict(c) for c in CODES]},
        fallback_title="",
        fallback_body="",
    )


@pytest.mark.parametrize("part", [0, 1], ids=["title", "body"])
def test_uz_cyrillic_notification_is_not_mixed_script(part):
    text = _rendered("uz-Cyrl")[part]
    cyr, lat = _scripts(text)
    assert cyr > 0, f"uz-Cyrl rendered no Cyrillic at all: {text!r}"
    assert lat == 0, (
        "an Uzbek-Cyrillic notification is written in two alphabets "
        f"(cyrillic={cyr}, latin={lat}): {text!r}"
    )


def test_latin_uzbek_is_untouched():
    """The fix must not transliterate the Latin locale."""
    for text in _rendered("uz"):
        cyr, _lat = _scripts(text)
        assert cyr == 0, f"uz must stay Latin: {text!r}"


def test_russian_is_untouched():
    for text in _rendered("ru"):
        assert "qizil" not in text and "allergiya" not in text, (
            f"ru fell through to Uzbek: {text!r}"
        )


@pytest.mark.parametrize("lang", ["en", "ru", "uz", "uz-Cyrl"])
def test_no_placeholder_survives_when_the_param_is_supplied(lang):
    title, body = render(
        "plan_requires_review",
        lang,
        {"escalation_codes": [dict(c) for c in CODES], "patient_name": "Nilufar"},
        fallback_title="",
        fallback_body="",
    )
    for text in (title, body):
        assert "{" not in text, f"{lang} left a placeholder unrendered: {text!r}"


# The eight codes main still EMITS but had no labels for, so a Russian or Uzbek
# doctor read the raw code in English on the alert that explains why a generated
# plan needs review. Ported from production 32188c53.
RESTORED_CODES = [
    "unverifiable_claim_withheld",
    "clinical_gaps_disclosed",
    "case_obligation_uncovered",
    "case_claim_not_independently_entailed",
    "record_case_conflict",
    "clinical_context_requires_clinician_input",
    "fabricated_patient_data",
    "ungrounded_invention_withheld",
]


@pytest.mark.parametrize("code", RESTORED_CODES)
@pytest.mark.parametrize("lang", ["ru", "uz", "uz-Cyrl"])
def test_every_escalation_code_is_translated(code, lang):
    """The English fallback `code.replace("_", " ")` must never reach a reader."""
    title, body = render(
        "plan_requires_review",
        lang,
        {"escalation_codes": [{"code": code, "count": 1}], "patient_name": "Nilufar"},
        fallback_title="",
        fallback_body="",
    )
    english = code.replace("_", " ")
    assert english not in body, f"{lang} shows the raw code in English: {body!r}"
