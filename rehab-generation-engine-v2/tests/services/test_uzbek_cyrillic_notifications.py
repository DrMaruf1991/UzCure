"""Notifications must reach a Cyrillic reader in Cyrillic.

The template registry holds 204 strings in en/ru/uz and none in uz-Cyrl, so
every notification rendered in Latin script for a Cyrillic reader. Measured live
on the caregiver reminders screen: the interface was uz-Cyrl and the reminder
titles read "Dori qabuli o'tkazib yuborildi".

Authoring 204 clinical strings is a content project. Transliteration is not
translation — it cannot change what a sentence says, only how its letters are
drawn — so it is an acceptable floor here where machine translation would not
be. What makes it defensible is that it is measurable, and these tests measure
it rather than asserting it.

The frontend locale corpus is the yardstick: ~4,000 keys exist in BOTH Uzbek
Latin and hand-authored Uzbek Cyrillic. `test_transliteration_matches_human_authored_uzbek`
holds the mapping to that human output, so a change that quietly degrades it
fails here instead of in a clinician's inbox.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from app.core.uzbek_translit import cyrillic_to_latin, latin_to_cyrillic
from app.services.notification_templates import render

# The web candidate's catalogues: MYREHAB_FRONTEND_LOCALES_DIR (the variable the host's
# compensation-copy test already reads, set by the release gate), else a sibling checkout.
LOCALES = Path(
    os.environ.get("MYREHAB_FRONTEND_LOCALES_DIR")
    or Path(__file__).resolve().parents[2].parent / "myrehab-frontend" / "apps" / "web" / "src" / "locales"
)


def test_placeholders_survive_transliteration():
    """A transliterated placeholder would never resolve against its params."""
    out = latin_to_cyrillic("{drug_name} ({slot}) qabuli belgilanmadi")
    assert "{drug_name}" in out and "{slot}" in out, out
    assert "қабули белгиланмади" in out


def test_word_initial_e_differs_from_medial_e():
    """The rule that cost 1,281 mismatches when it was assumed away."""
    assert latin_to_cyrillic("Eng") == "Энг"
    assert latin_to_cyrillic("veb") == "веб"


def test_digraphs_and_apostrophe_forms():
    assert latin_to_cyrillic("o'tkazib") == "ўтказиб"
    assert latin_to_cyrillic("ogʻriq") == "оғриқ"
    assert latin_to_cyrillic("mashq") == "машқ"
    assert latin_to_cyrillic("chap") == "чап"


def test_empty_and_non_uzbek_input_is_safe():
    assert latin_to_cyrillic("") == ""
    assert latin_to_cyrillic("2026-08-23 10:00") == "2026-08-23 10:00"


def test_round_trip_back_to_latin_is_recognisable():
    """Not identity — the Latin alphabet has forms Cyrillic collapses — but the
    existing Cyrillic->Latin mapping must recognise what this produces."""
    latin = "Dori qabuli o'tkazib yuborildi"
    back = cyrillic_to_latin(latin_to_cyrillic(latin))
    assert "Dori" in back and "yuborildi" in back


def test_notification_renders_in_cyrillic_for_a_cyrillic_reader():
    """The production case: the same template, two scripts."""
    params = {"drug_name": "Aspirin", "slot": "08:00"}
    title_uz, body_uz = render("medication_missed_caregiver", "uz", params)
    title_cy, body_cy = render("medication_missed_caregiver", "uz-Cyrl", params)

    assert title_uz and title_cy
    assert title_cy != title_uz, "uz-Cyrl fell through to the Latin string."
    # Cyrillic script, and the parameters still intact.
    assert any("Ѐ" <= ch <= "ӿ" for ch in title_cy), title_cy
    assert "08:00" in body_cy and "Aspirin" in body_cy, body_cy


def test_unknown_language_still_falls_back_rather_than_failing():
    title, _ = render("medication_missed_caregiver", "fr", {"drug_name": "X", "slot": "08:00"})
    assert title


@pytest.mark.skipif(not LOCALES.exists(), reason="frontend locale corpus not available; set MYREHAB_FRONTEND_LOCALES_DIR")
def test_transliteration_matches_human_authored_uzbek():
    """Hold the mapping to human output on ~4,000 real strings.

    Measured at 97.3% when this was written. The residual is largely not
    fixable by a rule: the corpus is split on acronyms (58 kept Latin, 65
    transliterated) and some pairs are independent translations rather than
    transliterations. The floor is set below the measurement so ordinary corpus
    edits do not fail the build, but a real regression in the mapping does.
    """
    uz = json.loads((LOCALES / "uz.json").read_text(encoding="utf-8"))
    cyr = json.loads((LOCALES / "uz-Cyrl.json").read_text(encoding="utf-8"))
    shared = [
        key for key in uz
        if key in cyr and isinstance(uz[key], str) and isinstance(cyr[key], str)
    ]
    assert len(shared) > 1000, f"expected a substantial corpus, got {len(shared)}"

    exact = sum(1 for key in shared if latin_to_cyrillic(uz[key]) == cyr[key])
    ratio = exact / len(shared)
    assert ratio >= 0.95, (
        f"transliteration reproduces only {ratio:.1%} of {len(shared)} hand-authored "
        f"Cyrillic strings; it was 97.3% when this rule set was fitted."
    )
