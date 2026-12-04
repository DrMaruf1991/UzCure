"""Ledger DPB-2, DPB-3: Uzbek script conversion follows the official orthography
where a RULE decides.

* DPB-2: `latin_to_cyrillic` lost all-caps digraphs (YELKA -> ЙЕЛКА, TSIKL ->
  ТСИКЛ) and the s-ʼ-h separator (Isʼhoq -> Исъҳоқ).
* DPB-3: the strict reader the registry integrity gate relies on misread ъ
  before е (инъекция), ъ after ў (мўътадил) and the сҳ pair (Исҳоқ), so correct
  pairs were flagged as diverging.

Residual, by design: ь, ъ and э inside loanwords (инсульт, мўътадил from
moʻtadil) are lexical, not letter rules; no rule can recover them from Latin,
so authored uz-Cyrl text must win wherever it exists.

Orthography only: every expectation below is a letter rule of the 1995 Uzbek
Latin alphabet, not vocabulary.
"""

from __future__ import annotations

import pytest

from app.core.exercise_locale import uzbek_script_mismatches
from app.core.uzbek_translit import cyrillic_to_latin_strict, latin_to_cyrillic

# ── DPB-2 ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("latin", "cyrillic"),
    [
        ("YELKA", "ЕЛКА"),
        ("TSIKL", "ЦИКЛ"),
        ("Isʼhoq", "Исҳоқ"),
        ("asʼhob", "асҳоб"),
        ("chap yelka", "чап елка"),
        ("operatsiya", "операция"),
    ],
)
def test_latin_to_cyrillic_applies_the_rule_decided_letters(latin, cyrillic):
    assert latin_to_cyrillic(latin) == cyrillic


# ── DPB-3 ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("cyrillic", "latin"),
    [
        ("инъекция", "inyeksiya"),
        ("объект", "obyekt"),
        ("подъём", "podyom"),
        ("мўътадил", "moʻtadil"),
        ("Исҳоқ", "Isʼhoq"),
        ("таълим", "taʼlim"),
        # After a vowel ъ is the tutuq before е/ё/ю/я too (staging registry, 24 texts: меъёр).
        ("меъёр", "meʼyor"),
        ("меъёрлаш", "meʼyorlash"),
        ("маъюс", "maʼyus"),
    ],
)
def test_strict_reader_follows_the_official_rules(cyrillic, latin):
    assert cyrillic_to_latin_strict(cyrillic) == latin


@pytest.mark.parametrize(
    ("latin", "cyrillic"),
    [("inyeksiya", "инъекция"), ("obyekt", "объект"), ("moʻtadil", "мўътадил"), ("Isʼhoq", "Исҳоқ")],
)
def test_correct_pairs_are_not_flagged_as_diverging(latin, cyrillic):
    assert uzbek_script_mismatches(latin, cyrillic) == []


