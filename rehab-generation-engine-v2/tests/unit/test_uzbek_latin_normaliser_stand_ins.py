"""Ledger DPB-9: the uz-Latn normaliser corrects every stand-in for ʻ/ʼ and
leaves eponyms and verbatim case text alone.
"""

from __future__ import annotations

import pytest

from app.core.uzbek_orthography import normalise_uzbek_latin, normalise_uzbek_latin_tree

# ── DPB-9 ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("o`ng", "oʻng"),
        ("oʼng tizza", "oʻng tizza"),
        ("gʼoz", "gʻoz"),
        ("ta`lim", "taʼlim"),
    ],
)
def test_backtick_and_modifier_apostrophe_standing_for_letters_are_corrected(raw, expected):
    assert normalise_uzbek_latin(raw) == expected


@pytest.mark.parametrize("name", ["O'Brien", "D'Amico", "O’Connor"])
def test_an_eponym_keeps_its_apostrophe(name):
    text = f"{name} testi musbat"
    assert normalise_uzbek_latin(text) == text


def test_an_all_caps_uzbek_word_is_still_corrected():
    assert normalise_uzbek_latin("O'ZBEKISTON") == "OʻZBEKISTON"


def test_a_case_sourced_finding_subject_is_verbatim():
    tree = {
        "findings": [
            {"subject": "bo'yin og'rig'i", "subject_source": "case", "detail": "bo'yin"},
            {"subject": "bo'yin", "subject_source": "author"},
        ]
    }
    out = normalise_uzbek_latin_tree(tree)
    assert out["findings"][0]["subject"] == "bo'yin og'rig'i"
    assert out["findings"][0]["detail"] == "boʻyin"
    assert out["findings"][1]["subject"] == "boʻyin"
