"""Uzbek script transliteration, both directions (2019 standard).

Why: same case history text in either script must produce identical LLM input
so idempotency hashes match and downstream output is stable. Mapping is
intentionally lossy on Russian-only chars (ы, ь, э mapped pragmatically) — only
invoke when the text is recognised as Uzbek-Cyrillic via `is_uzbek_cyrillic`.
"""

from __future__ import annotations

import re

_UZBEK_DIGRAPHS: tuple[tuple[str, str], ...] = (
    ("Ё", "Yo"),
    ("ё", "yo"),
    ("Ю", "Yu"),
    ("ю", "yu"),
    ("Я", "Ya"),
    ("я", "ya"),
    ("Ч", "Ch"),
    ("ч", "ch"),
    ("Ш", "Sh"),
    ("ш", "sh"),
    ("Ў", "O'"),
    ("ў", "o'"),
    ("Ғ", "G'"),
    ("ғ", "g'"),
)

_UZBEK_SINGLES: dict[str, str] = {
    "А": "A",
    "а": "a",
    "Б": "B",
    "б": "b",
    "В": "V",
    "в": "v",
    "Г": "G",
    "г": "g",
    "Д": "D",
    "д": "d",
    "Е": "E",
    "е": "e",
    "Ж": "J",
    "ж": "j",
    "З": "Z",
    "з": "z",
    "И": "I",
    "и": "i",
    "Й": "Y",
    "й": "y",
    "К": "K",
    "к": "k",
    "Л": "L",
    "л": "l",
    "М": "M",
    "м": "m",
    "Н": "N",
    "н": "n",
    "О": "O",
    "о": "o",
    "П": "P",
    "п": "p",
    "Р": "R",
    "р": "r",
    "С": "S",
    "с": "s",
    "Т": "T",
    "т": "t",
    "У": "U",
    "у": "u",
    "Ф": "F",
    "ф": "f",
    "Х": "X",
    "х": "x",
    "Ц": "S",
    "ц": "s",
    "Қ": "Q",
    "қ": "q",
    "Ҳ": "H",
    "ҳ": "h",
    "Ъ": "'",
    "ъ": "'",
    "Ь": "",
    "ь": "",
    "Ы": "I",
    "ы": "i",
    "Э": "E",
    "э": "e",
}

_UZBEK_MARKERS = re.compile(r"[ўғқҳЎҒҚҲ]")


def is_uzbek_cyrillic(text: str) -> bool:
    """Return True iff text contains Uzbek-only Cyrillic markers (ў, ғ, қ, ҳ).

    Pure-Russian Cyrillic does not include these characters, so this avoids
    accidentally transliterating Russian input.
    """
    return bool(_UZBEK_MARKERS.search(text))


def cyrillic_to_latin(text: str) -> str:
    """Transliterate Uzbek-Cyrillic text to Latin (2019 alphabet).

    No-op for ASCII / already-Latin text. Safe to call unconditionally — only
    Cyrillic characters are touched.
    """
    if not text:
        return text
    out = text
    for cyr, lat in _UZBEK_DIGRAPHS:
        out = out.replace(cyr, lat)
    out = "".join(_UZBEK_SINGLES.get(ch, ch) for ch in out)
    return out


# ════════════════════════════════════════════════════════════════════════
# Latin → Cyrillic
# ════════════════════════════════════════════════════════════════════════
#
# The notification template registry holds 204 strings in en/ru/uz and none in
# uz-Cyrl, so every notification renders in Latin script for a Cyrillic reader.
# Authoring 204 clinical strings is a content project; converting script is not.
# Transliteration cannot change what a sentence says, only how its letters are
# drawn, which is why it is an acceptable fallback where translation would not
# be.
#
# The ruleset below was not written from a grammar, it was fitted against the
# frontend locale corpus, which holds ~4,000 keys in BOTH Uzbek Latin and
# hand-authored Uzbek Cyrillic. Measured against that human output it reproduces
# 3,900 of 4,008 strings exactly (97.3%).
#
# Two rules came out of that measurement rather than from theory:
#   * `e` is `е` mid-word but `э` word-initially. Assuming `э` everywhere cost
#     1,281 mismatches on its own.
#   * `ts` is `ц`. Dropping that rule looked tidier and cost 122 mismatches.
#
# The residual 2.7% is largely not fixable by a rule: the corpus is split on
# acronyms (58 kept in Latin, 65 transliterated, with no pattern), and some
# pairs are independent translations rather than transliterations, so no mapping
# could reconcile them. Authored uz-Cyrl strings should win over this wherever
# they exist; this is the floor, not the ceiling.

_LATIN_DIGRAPHS: tuple[tuple[str, str], ...] = (
    # s + tutuq + h is the pair с+ҳ written apart so it is not read as sh
    # (Isʼhoq = Исҳоқ). Replaced before "sh" and before the tutuq becomes ъ.
    *(
        (f"{s}{mark}{h}", f"{cs}{ch}")
        for s, cs in (("s", "с"), ("S", "С"))
        for h, ch in (("h", "ҳ"), ("H", "Ҳ"))
        for mark in ("ʼ", "'", "‘", "’")
    ),
    ("o'", "ў"),
    ("o‘", "ў"),
    ("oʻ", "ў"),
    ("o’", "ў"),
    ("O'", "Ў"),
    ("O‘", "Ў"),
    ("Oʻ", "Ў"),
    ("O’", "Ў"),
    ("g'", "ғ"),
    ("g‘", "ғ"),
    ("gʻ", "ғ"),
    ("g’", "ғ"),
    ("G'", "Ғ"),
    ("G‘", "Ғ"),
    ("Gʻ", "Ғ"),
    ("G’", "Ғ"),
    ("sh", "ш"),
    ("Sh", "Ш"),
    ("SH", "Ш"),
    ("ch", "ч"),
    ("Ch", "Ч"),
    ("CH", "Ч"),
    ("yo", "ё"),
    ("Yo", "Ё"),
    ("YO", "Ё"),
    ("yu", "ю"),
    ("Yu", "Ю"),
    ("YU", "Ю"),
    ("ya", "я"),
    ("Ya", "Я"),
    ("YA", "Я"),
    ("ye", "е"),
    ("Ye", "Е"),
    ("YE", "Е"),
    ("ts", "ц"),
    ("Ts", "Ц"),
    ("TS", "Ц"),
)

_LATIN_SINGLES: dict[str, str] = {
    "a": "а",
    "b": "б",
    "d": "д",
    "e": "е",
    "f": "ф",
    "g": "г",
    "h": "ҳ",
    "i": "и",
    "j": "ж",
    "k": "к",
    "l": "л",
    "m": "м",
    "n": "н",
    "o": "о",
    "p": "п",
    "q": "қ",
    "r": "р",
    "s": "с",
    "t": "т",
    "u": "у",
    "v": "в",
    "x": "х",
    "y": "й",
    "z": "з",
    "A": "А",
    "B": "Б",
    "D": "Д",
    "E": "Е",
    "F": "Ф",
    "G": "Г",
    "H": "Ҳ",
    "I": "И",
    "J": "Ж",
    "K": "К",
    "L": "Л",
    "M": "М",
    "N": "Н",
    "O": "О",
    "P": "П",
    "Q": "Қ",
    "R": "Р",
    "S": "С",
    "T": "Т",
    "U": "У",
    "V": "В",
    "X": "Х",
    "Y": "Й",
    "Z": "З",
    "'": "ъ",
    "‘": "ъ",
    "ʻ": "ъ",
    "’": "ъ",
    # U+02BC MODIFIER LETTER APOSTROPHE is the tutuq belgisi the app actually
    # emits in Uzbek Latin (e.g. "taʼlim"); in Uzbek Cyrillic it is ъ
    # ("таълим"). It was missing here, so 136 corpus strings kept a
    # stray ʼ instead of ъ and dragged the transliteration gate below 95%.
    "ʼ": "ъ",
}

_PLACEHOLDER_RE = re.compile(r"\{[^}]*\}")
_APOSTROPHES = "‘’ʻʼ'"
_WORD_INITIAL_E = re.compile(r"(?<![0-9A-Za-z" + _APOSTROPHES + r"])e")
_WORD_INITIAL_E_UPPER = re.compile(r"(?<![0-9A-Za-z" + _APOSTROPHES + r"])E")

# Private-use sentinels: never present in clinical copy, so they cannot collide
# with real text the way a printable marker could.
_HOLE_OPEN = ""
_HOLE_CLOSE = ""
_E_MARK = ""
_E_MARK_UPPER = ""


def latin_to_cyrillic(text: str) -> str:
    """Render Uzbek Latin text in Cyrillic script.

    `{placeholder}` tokens pass through untouched — they are code, not prose,
    and a transliterated placeholder would never resolve against its params.
    """
    if not text:
        return text

    holes: list[str] = []

    def _stash(match) -> str:
        holes.append(match.group(0))
        return f"{_HOLE_OPEN}{len(holes) - 1}{_HOLE_CLOSE}"

    work = _PLACEHOLDER_RE.sub(_stash, text)
    work = _WORD_INITIAL_E.sub(_E_MARK, work)
    work = _WORD_INITIAL_E_UPPER.sub(_E_MARK_UPPER, work)
    for lat, cyr in _LATIN_DIGRAPHS:
        work = work.replace(lat, cyr)
    work = "".join(_LATIN_SINGLES.get(ch, ch) for ch in work)
    work = work.replace(_E_MARK, "э").replace(_E_MARK_UPPER, "Э")
    for index, original in enumerate(holes):
        work = work.replace(f"{_HOLE_OPEN}{index}{_HOLE_CLOSE}", original)
    return work


# ════════════════════════════════════════════════════════════════════════
# Strict Cyrillic → Latin (orthography check, not display)
# ════════════════════════════════════════════════════════════════════════
#
# `cyrillic_to_latin` above is deliberately lossy: е is always `e` and ц is
# always `s`, which is right for hashing two spellings of one case history to
# the same key. That same lossiness makes it useless for deciding whether an
# Uzbek Cyrillic text and an Uzbek Latin text are the same text. Measured on the
# exercise catalogue it passed "функсия" against "funksiya" and "аероб" against
# "aerob", which are Cyrillic spelling errors a patient reads.
#
# This function applies the official orthography rules exactly, so a word pair
# matches only when both spellings are correct renderings of one another:
#   * е is `ye` at the start of a word and after a vowel, otherwise `e`
#     (ечинг → yeching, диета → diyeta, келинг → keling); э is always `e`;
#   * ц is `ts` between vowels and `s` elsewhere (операция → operatsiya,
#     функция → funksiya, церебрал → serebral);
#   * ў/ғ are oʻ/gʻ with U+02BB, ъ is the tutuq belgisi U+02BC, ь is dropped.
_STRICT_VOWELS = frozenset("аеёиоуэюяўАЕЁИОУЭЮЯЎ")
_STRICT_MAP = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "ж": "j", "з": "z",
    "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "x",
    "ч": "ch", "ш": "sh", "щ": "sh", "ы": "i", "ь": "", "э": "e", "ю": "yu",
    "я": "ya", "ё": "yo", "ў": "oʻ", "қ": "q", "ғ": "gʻ", "ҳ": "h", "ъ": "ʼ",
}


#   * ъ is silent between a consonant and е/ё/ю/я, where the Latin y carries the separation
#     (инъекция → inyeksiya, объект → obyekt, подъём → podyom); after a vowel it stays the
#     tutuq (меъёр → meʼyor, маъюс → maʼyus); and it is silent after ў,
#     whose Latin oʻ already marks it (мўътадил → moʻtadil); е after ъ is `ye`;
#   * с before ҳ is `sʼ`, so the pair is not read as the letter sh
#     (Исҳоқ → Isʼhoq).
_STRICT_IOTATED = frozenset("еёюяЕЁЮЯ")


def cyrillic_to_latin_strict(text: str) -> str:
    """Render Uzbek Cyrillic in Latin by the official rules, for comparison."""
    if not text:
        return text
    out: list[str] = []
    for index, char in enumerate(text):
        lower = char.lower()
        previous = text[index - 1] if index else ""
        following = text[index + 1] if index + 1 < len(text) else ""
        if lower == "ц":
            latin = "ts" if previous in _STRICT_VOWELS and following in _STRICT_VOWELS else "s"
        elif lower == "ъ" and (
            (following in _STRICT_IOTATED and previous not in _STRICT_VOWELS) or previous.lower() == "ў"
        ):
            latin = ""
        elif lower == "с" and following.lower() == "ҳ":
            latin = "sʼ"
        elif lower == "е":
            starts_word = not previous or not previous.isalpha()
            latin = (
                "ye"
                if starts_word or previous in _STRICT_VOWELS or previous.lower() == "ъ"
                else "e"
            )
        else:
            latin = _STRICT_MAP.get(lower)
            if latin is None:
                out.append(char)
                continue
        if char != lower and latin:
            latin = latin[0].upper() + latin[1:]
        out.append(latin)
    return "".join(out)
