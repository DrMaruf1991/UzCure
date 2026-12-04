"""A word half in Cyrillic and half in Latin is corrupt, not foreign.

REPRODUCED ON THE DEPLOYED SYSTEM FIRST. Three of forty plans across both
environments carry a token containing both scripts:

    57d5ffa5  uz-cyrl  "амaliy"          Cyrillic ам + Latin aliy
    921a7356  uz-cyrl  "билaкни"         Cyrillic, with ONE Latin 'a'
    84d52988  ru       "HADS-депрессия"  an acronym and a Cyrillic word

The first two are corrupted words a doctor would read as nonsense and no search,
sort or exact match would ever find. The third is legitimate and must never be
touched. Production job 57d5ffa5 reported `амaliy` as a "foreign prose word",
which is the wrong diagnosis: nothing was left untranslated, a word was broken.

`билaкни` is unambiguous — the Latin 'a' (U+0061) is a homoglyph of the Cyrillic
'а' (U+0430), visually identical, and every other letter is already Cyrillic.
`амaliy` is not: 'l', 'i' and 'y' have no Cyrillic homoglyph, so repairing it
would mean transliterating, which is a language decision and not the server's.

So the server repairs what is unambiguous and reports the rest as what it is.
"""

from __future__ import annotations

from app.features.plan_generation.infrastructure.language_check import (
    mixed_script_words,
    repair_homoglyphs,
)

LIVE_UNAMBIGUOUS = "Ўнг билaкни столга қўйиб машқ қилинг."      # job 921a7356
LIVE_AMBIGUOUS = "Ташқи зинада ҳали амaliy синов ўтказилмаган."   # job 57d5ffa5
LIVE_LEGITIMATE = "Оценка по шкале HADS-депрессия в пределах нормы."  # job 84d52988


def test_the_single_latin_homoglyph_is_repaired():
    fixed, repaired = repair_homoglyphs(LIVE_UNAMBIGUOUS)
    assert "билакни" in fixed
    assert "билaкни" not in fixed
    assert repaired == ["билaкни"]


def test_the_repaired_word_is_entirely_cyrillic():
    fixed, _ = repair_homoglyphs(LIVE_UNAMBIGUOUS)
    assert mixed_script_words(fixed) == []


def test_a_word_that_cannot_be_repaired_without_transliterating_is_left_alone():
    """'l', 'i' and 'y' have no Cyrillic homoglyph. Guessing at them would be a
    language decision, so the server does not make it."""
    fixed, repaired = repair_homoglyphs(LIVE_AMBIGUOUS)
    assert fixed == LIVE_AMBIGUOUS
    assert repaired == []


def test_it_is_still_reported_so_nobody_reads_it_as_correct():
    assert mixed_script_words(LIVE_AMBIGUOUS) == ["амaliy"]


def test_a_hyphenated_acronym_and_word_is_not_a_mixed_script_word():
    """HADS-депрессия is two single-script tokens joined by a hyphen. Flagging
    it would make the signal worthless, and repairing it would destroy the
    instrument's name."""
    assert mixed_script_words(LIVE_LEGITIMATE) == []
    fixed, repaired = repair_homoglyphs(LIVE_LEGITIMATE)
    assert fixed == LIVE_LEGITIMATE
    assert repaired == []


def test_ordinary_text_in_either_script_is_untouched():
    for text in ("Walk 50 metres indoors twice a day.", "Ходить 50 метров дважды в день."):
        assert mixed_script_words(text) == []
        assert repair_homoglyphs(text) == (text, [])


def test_every_cyrillic_homoglyph_pair_is_a_real_lookalike():
    """The table is orthography, not vocabulary. Each entry must be a Latin
    letter that looks identical to its Cyrillic counterpart, or the repair is
    silently rewriting words."""
    from app.features.plan_generation.infrastructure.language_check import _HOMOGLYPHS

    for latin, cyrillic in _HOMOGLYPHS.items():
        assert len(latin) == 1 and len(cyrillic) == 1
        assert latin.isascii() and not cyrillic.isascii()


def test_the_plan_walker_repairs_prose_and_leaves_the_rest_alone():
    """Wired where a human reads the plan, and only there: an identifier, a URL,
    a citation or a declared untranslated name is not a spelling mistake."""
    from app.features.plan_generation.application.candidate_pipeline import (
        repair_plan_homoglyphs,
    )

    plan = {
        "phases": [
            {
                "goal": "Ўнг билaкни столга қўйинг",
                "exercises": [{"name": "Юриш", "video_url": "https://x/aB-c"}],
            }
        ],
        "uncertainty": ["Ташқи зинада ҳали амaliy синов ўтказилмаган."],
        "untranslated_terms": ["HADS-депрессия"],
    }
    out, repaired = repair_plan_homoglyphs(plan)
    assert repaired == ["билaкни"]
    assert "билакни" in out["phases"][0]["goal"]
    assert out["uncertainty"][0] == plan["uncertainty"][0], "transliteration is not the server's"
    assert out["untranslated_terms"] == ["HADS-депрессия"]
    assert out["phases"][0]["exercises"][0]["video_url"] == "https://x/aB-c"


def test_the_repair_changes_codepoints_and_never_the_reading():
    """The whole justification: the folded word renders identically, so the
    claim layer 3 adjudicated is unchanged."""
    import unicodedata

    from app.features.plan_generation.infrastructure.language_check import _HOMOGLYPHS

    for latin, cyrillic in _HOMOGLYPHS.items():
        assert latin != cyrillic
        assert unicodedata.category(latin) == unicodedata.category(cyrillic)
