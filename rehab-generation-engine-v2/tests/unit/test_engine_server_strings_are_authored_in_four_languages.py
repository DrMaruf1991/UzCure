"""Ledger HX F§4.1/F§4.3/CB§8 (server-string half): every server message the
engine can return is AUTHORED in en, ru, uz and uz-Cyrl.

The catalogue carried en/ru/uz only, so `get_message` answered an Uzbek-Cyrillic
reader by letter-substituting the Latin string, which cannot recover loanword
letters (ь, ъ, э) and was never reviewed. The keys are derived from the code
(every `MessageKey.X` referenced under app/), so a key the engine starts using
tomorrow is held to the same rule without editing this test.
"""

from __future__ import annotations

import ast
import re

import pytest

from app.core.messages import MESSAGES, MessageKey, get_message
from tests._engine_scope import engine_python_files

_LANGS = ("en", "ru", "uz", "uz-cyrl")
_CYRILLIC = re.compile(r"[Ѐ-ӿ]")
_LATIN_WORD = re.compile(r"[A-Za-z]{2,}")


def _referenced_keys() -> list[str]:
    found: set[str] = set()
    # The engine's own modules: in the assembled backend app/ also holds host modules (tests/_engine_scope.py).
    for path in engine_python_files("app"):
        if path.name == "messages.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "MessageKey"
            ):
                found.add(node.attr)
    return sorted(found)


REFERENCED = _referenced_keys()


def test_the_engine_references_message_keys():
    assert len(REFERENCED) >= 10


@pytest.mark.parametrize("name", REFERENCED)
def test_every_referenced_message_is_authored_in_four_languages(name):
    entry = MESSAGES[MessageKey[name]]
    missing = [lang for lang in _LANGS if not str(entry.get(lang) or "").strip()]
    assert missing == [], f"{name} lacks {missing}"


@pytest.mark.parametrize("name", REFERENCED)
def test_each_language_is_written_in_its_own_script(name):
    entry = MESSAGES[MessageKey[name]]
    for lang in ("ru", "uz-cyrl"):
        assert _CYRILLIC.search(entry[lang]), f"{name}.{lang} is not Cyrillic"
    assert not _CYRILLIC.search(entry["uz"]), f"{name}.uz is not Latin"
    # Uzbek Cyrillic is not Russian: ы and щ do not exist in its alphabet.
    assert not re.search(r"[ыщ]", entry["uz-cyrl"]), f"{name}.uz-cyrl reads as Russian"


@pytest.mark.parametrize("name", REFERENCED)
def test_the_cyrillic_reader_gets_the_authored_string(name):
    key = MessageKey[name]
    assert get_message(key, "uz-Cyrl") == MESSAGES[key]["uz-cyrl"]
