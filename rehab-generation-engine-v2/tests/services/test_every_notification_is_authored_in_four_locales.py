"""Every notification text is authored in en, ru, uz and uz-Cyrl (gap 4, v2-api-contract).

Before: 241 of the registry's 251 localized blocks (every template title and body,
every action / status / escalation / event label) had no uz-Cyrl entry, and a
Cyrillic reader got `latin_to_cyrillic(uz)` at render time
(notification_templates.render, _localized_param_label). A letter-by-letter
conversion cannot spell a brand, an acronym or a loanword (MyRehab -> МйРеҳаб,
Adherence -> Адҳеренcе with a Latin c, puls -> пулс, siklida -> сиклида), and the
per-template labels (`teleconsult_change.action`, `patient_alert.kind`, ...)
were not converted at all: a Cyrillic sentence carried a Latin word.

The checks are the repository's own (app.core.exercise_locale, the registry's
orthography gate; language_check.mixed_script_words): no word list.
"""

from __future__ import annotations

import re

import pytest

from app.core.exercise_locale import (
    cyrillic_loanword_misspellings,
    russian_word_stems,
    uzbek_parity_problems,
)
from app.features.plan_generation.infrastructure.language_check import mixed_script_words
from app.services import notification_templates as nt

LOCALES = ("en", "ru", "uz", "uz-Cyrl")
_PLACEHOLDER = re.compile(r"\{[^{}]+\}")
_LATIN_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9]*")


def _blocks():
    for key, entry in nt.TEMPLATES.items():
        for field in ("title", "body"):
            if field in entry:
                yield f"TEMPLATES/{key}/{field}", entry[field]
    for template, vocab in nt.ACTION_LABELS.items():
        for value, block in vocab.items():
            yield f"ACTION_LABELS/{template}/{value}", block
    for code, block in nt._ESCALATION_CODE_LABELS.items():
        yield f"_ESCALATION_CODE_LABELS/{code}", block
    yield "_UNLABELLED_ESCALATION", nt._UNLABELLED_ESCALATION
    for event, block in nt._EVENT_TYPE_LABELS.items():
        yield f"_EVENT_TYPE_LABELS/{event}", block


BLOCKS = dict(_blocks())
RUSSIAN = russian_word_stems(block.get("ru", "") for block in BLOCKS.values())


def test_the_registry_is_walked_whole():
    assert len(BLOCKS) >= 250, len(BLOCKS)


@pytest.mark.parametrize("name", sorted(BLOCKS))
def test_every_block_is_authored_in_all_four_locales(name):
    block = BLOCKS[name]
    missing = [locale for locale in LOCALES if not str(block.get(locale) or "").strip()]
    assert missing == [], f"{name}: no authored {missing}"
    placeholders = {locale: sorted(_PLACEHOLDER.findall(block[locale])) for locale in LOCALES}
    assert len({tuple(v) for v in placeholders.values()}) == 1, f"{name}: placeholders differ {placeholders}"


@pytest.mark.parametrize("name", sorted(BLOCKS))
def test_the_cyrillic_is_the_uzbek_text_in_correct_cyrillic_orthography(name):
    block = BLOCKS[name]
    latin, cyrillic = block.get("uz") or "", block.get("uz-Cyrl") or ""
    # One text in two scripts, read back by the official rules; Latin uses U+02BB/U+02BC;
    # a native t+s is not written ц.
    assert uzbek_parity_problems(latin, cyrillic) == [], (name, latin, cyrillic)
    # A loanword keeps the Cyrillic spelling Russian gives it (функция, not функсия).
    assert cyrillic_loanword_misspellings(cyrillic, RUSSIAN) == [], (name, cyrillic)
    # No word half in one script and half in the other.
    assert mixed_script_words(_PLACEHOLDER.sub(" ", cyrillic)) == [], (name, cyrillic)
    # A Latin word in the Cyrillic text is only a symbol the Latin text carries as is
    # (a brand, an acronym, a unit), never an untransliterated Uzbek word.
    latin_tokens = set(_LATIN_TOKEN.findall(_PLACEHOLDER.sub(" ", latin)))
    stray = [t for t in _LATIN_TOKEN.findall(_PLACEHOLDER.sub(" ", cyrillic)) if t not in latin_tokens]
    assert stray == [], (name, stray)


def _params(key: str) -> dict:
    names = set(_PLACEHOLDER.findall(" ".join(nt.TEMPLATES[key].get(f, {}).get("en", "") for f in ("title", "body"))))
    return {name.strip("{}"): "7" for name in names}


def _localized_param_cases():
    for key in nt.TEMPLATES:
        yield key, _params(key)
    for template, params in nt._LOCALIZED_PARAM_KEYS.items():
        for param in params:
            for raw in nt.ACTION_LABELS.get(template, {}):
                yield template, {**_params(template), param: raw}
    for raw in nt.ACTION_LABELS.get("_lead_label", {}):
        yield "teleconsult_reminder_patient", {**_params("teleconsult_reminder_patient"), "lead_label": raw}
    codes = [{"code": code, "count": 2} for code in nt._ESCALATION_CODE_LABELS] + [{"code": "not_labelled"}]
    yield "plan_requires_review", {"escalation_codes": codes}
    yield "tier2_digest_summary", {"count": 3, "events": {event: 2 for event in nt._EVENT_TYPE_LABELS}}


def test_a_cyrillic_reader_gets_authored_text_never_a_render_time_conversion(monkeypatch):
    from app.core import uzbek_translit

    def converted(text):
        raise AssertionError(f"rendered by letter conversion: {text!r}")

    monkeypatch.setattr(uzbek_translit, "latin_to_cyrillic", converted)
    # A Latin token in a rendered Cyrillic notification can only come from an
    # authored uz-Cyrl text (each of which passes the check above) or a parameter.
    authored = {t for block in BLOCKS.values() for t in _LATIN_TOKEN.findall(_PLACEHOLDER.sub(" ", block.get("uz-Cyrl") or ""))}
    for key, params in _localized_param_cases():
        for text in nt.render(key, "uz-Cyrl", params):
            assert mixed_script_words(text) == [], (key, params, text)
            stray = [t for t in _LATIN_TOKEN.findall(text) if t not in authored and t != "7"]
            assert stray == [], (key, params, text)


def test_a_localized_label_reaches_a_cyrillic_sentence_in_cyrillic():
    title, _ = nt.render("teleconsult_change", "uz-Cyrl", {"action": "booked", "patient_name": "7"})
    assert title == nt.TEMPLATES["teleconsult_change"]["title"]["uz-Cyrl"].format(
        action=nt.ACTION_LABELS["teleconsult_change"]["booked"]["uz-Cyrl"], patient_name="7"
    )
