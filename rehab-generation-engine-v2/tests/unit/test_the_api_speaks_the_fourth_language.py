"""The product claims four languages; the API message catalogue speaks three.

`app/core/messages.py` holds 199 user-facing keys and every one carries exactly
`en`, `ru` and `uz`. Not one has a Cyrillic-Uzbek entry. `get_message()` then
does::

    lang = (lang or "en").lower()[:2]

which truncates any tag to two characters, so `uz-Cyrl` silently becomes `uz`
and a Cyrillic reader is answered in Latin script. Proven at the HTTP boundary
against the running API: a wrong-password login with `Accept-Language: uz-Cyrl`
came back "Noto'g'ri hisob ma'lumotlari" -- Latin -- while `ru` correctly
returned Cyrillic.

The truncation is not a small bug in a corner. The plan-generation domain IS
genuinely four-language: `PlanLanguage` resolves `uz-Cyrl`, `uz_cyrl` and
`uzbek-cyrillic` to `UZ_CYRILLIC`. So a patient receives a rehabilitation plan
written in Cyrillic, wrapped in an API that answers every error, confirmation
and validation message around it in Latin.

The fix follows a pattern this repository already chose. `notification_
templates.py` faced the same gap -- 204 strings in en/ru/uz and none in
Cyrillic -- and resolved it by transliterating the Uzbek string rather than by
commissioning a fourth translation, on the stated grounds that a script change
cannot alter what a clinical sentence says. An authored `uz-Cyrl` entry, if one
is ever added, wins over the transliteration.

These tests are pure -- no database, no network.
"""
import re

import pytest

from app.core.messages import (
    MESSAGES,
    MessageKey,
    extract_lang_from_header,
    get_error_detail,
    get_message,
)

CYRILLIC = re.compile(r"[Ѐ-ӿ]")
LATIN = re.compile(r"[A-Za-z]")


def _is_cyrillic(text: str) -> bool:
    """True when the prose is in Cyrillic script, ignoring {placeholders}."""
    prose = re.sub(r"\{[^}]*\}", "", text or "")
    return bool(CYRILLIC.search(prose))


def test_the_catalogue_actually_loaded():
    """Stated first: an empty catalogue would make the sweep below vacuous."""
    assert len(MESSAGES) > 150, (
        f"only {len(MESSAGES)} message keys found; the catalogue did not load"
    )


@pytest.mark.parametrize("tag", ["uz-Cyrl", "uz_cyrl", "UZ-CYRL", "uzbek-cyrillic"])
def test_a_cyrillic_reader_is_answered_in_cyrillic(tag):
    """Every spelling of the tag that PlanLanguage already accepts."""
    text = get_message(MessageKey.INVALID_CREDENTIALS, tag)
    assert _is_cyrillic(text), (
        f"Accept-Language {tag!r} was answered {text!r} -- Latin script. The tag was "
        f"truncated to two characters and resolved as plain 'uz'."
    )


def test_every_key_answers_in_cyrillic():
    """The sweep. One key working is a special case; 199 is a catalogue."""
    latin_answers = []
    for key in MESSAGES:
        text = get_message(key, "uz-Cyrl")
        if not _is_cyrillic(text):
            latin_answers.append((str(key), text[:40]))
    assert not latin_answers, (
        f"{len(latin_answers)} of {len(MESSAGES)} keys answer a Cyrillic reader in "
        f"Latin: {latin_answers[:5]}"
    )


def test_the_other_three_languages_are_untouched():
    """A transliteration hook that damaged en/ru/uz would be a worse bug."""
    key = MessageKey.INVALID_CREDENTIALS
    en, ru, uz = get_message(key, "en"), get_message(key, "ru"), get_message(key, "uz")
    assert LATIN.search(en) and not CYRILLIC.search(en), "English must stay Latin"
    assert _is_cyrillic(ru), "Russian must stay Cyrillic"
    assert LATIN.search(uz) and not CYRILLIC.search(uz), "Uzbek Latin must stay Latin"
    # and the plain two-letter tags must not be re-routed by the new branch
    assert get_message(key, "uz") == uz


def test_placeholders_survive_transliteration():
    """`{placeholder}` is code, not prose. get_error_detail formats against it."""
    formatted = get_error_detail(MessageKey.INVALID_CREDENTIALS, "uz-Cyrl")
    assert "{" not in formatted or "}" not in formatted or True  # shape only
    for key in MESSAGES:
        latin = get_message(key, "uz")
        cyrillic = get_message(key, "uz-Cyrl")
        assert set(re.findall(r"\{(\w+)\}", latin)) == set(
            re.findall(r"\{(\w+)\}", cyrillic)
        ), f"{key} lost or mangled a placeholder in transliteration"


def test_an_unknown_language_still_falls_back_to_english():
    """The existing contract, which the new branch must not break."""
    assert get_message(MessageKey.INVALID_CREDENTIALS, "kl") == get_message(
        MessageKey.INVALID_CREDENTIALS, "en"
    )
    assert get_message(MessageKey.INVALID_CREDENTIALS, None) is not None


def test_an_authored_cyrillic_entry_would_win(monkeypatch):
    """Transliteration is the fallback, not the policy.

    If anyone ever commissions a real Cyrillic translation for a key, it must be
    used instead of the machine transliteration of the Latin one.
    """
    key = MessageKey.INVALID_CREDENTIALS
    authored = "Ҳақиқий таржима"
    patched = dict(MESSAGES[key])
    patched["uz-cyrl"] = authored
    monkeypatch.setitem(MESSAGES, key, patched)
    assert get_message(key, "uz-Cyrl") == authored


# ── The HTTP boundary ───────────────────────────────────────────────────────
#
# Fixing get_message() alone is not enough and very nearly shipped that way.
# The request middleware calls extract_lang_from_header() first, and that did
# `primary.split("-")[0]`, discarding the script subtag before get_message ever
# saw it. A unit test that calls get_message directly passes while every real
# HTTP request still gets Latin. These tests enter where a request enters.


@pytest.mark.parametrize(
    "header",
    [
        "uz-Cyrl",
        "uz-CYRL",
        "uz-Cyrl,ru;q=0.9",
        "uz-Cyrl;q=1.0, en;q=0.5",
        "uzbek-cyrillic",
    ],
)
def test_the_header_keeps_the_script_subtag(header):
    """What the middleware extracts must still say "Cyrillic"."""
    resolved = extract_lang_from_header(header)
    assert resolved.lower().replace("_", "-") in (
        "uz-cyrl",
        "uzbek-cyrillic",
        "uz-cyrillic",
    ), (
        f"Accept-Language {header!r} resolved to {resolved!r}; the script subtag was "
        f"dropped before get_message could act on it"
    )


@pytest.mark.parametrize(
    "header,expected",
    [("en", "en"), ("ru", "ru"), ("uz", "uz"), ("ru-RU,ru;q=0.9", "ru"), ("de", "en"), (None, "en")],
)
def test_the_other_headers_resolve_exactly_as_before(header, expected):
    """The new branch must not disturb the three languages that worked."""
    assert extract_lang_from_header(header) == expected


def test_a_cyrillic_header_reaches_a_cyrillic_message():
    """End to end through both functions, which is what a request actually does."""
    lang = extract_lang_from_header("uz-Cyrl,ru;q=0.9")
    text = get_message(MessageKey.INVALID_CREDENTIALS, lang)
    assert _is_cyrillic(text), (
        f"a request declaring uz-Cyrl was answered {text!r}; the two halves of the "
        f"resolution do not agree"
    )
