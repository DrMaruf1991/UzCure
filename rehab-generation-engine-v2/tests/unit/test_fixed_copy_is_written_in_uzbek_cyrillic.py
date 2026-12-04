"""F-06 (Fable red-team, b90074c): fixed copy is WRITTEN in Uzbek Cyrillic, never transliterated at runtime.

app/core/messages.py:1386-1388 and app/services/notification_templates.py:2057 and :2163 turned the Latin
Uzbek string into Cyrillic letter by letter whenever a Cyrillic reader asked; 185 of the 209 message
entries had no written Cyrillic, so every one of them was produced that way. The owner ruled runtime
transliteration a defect, and it was one: it wrote "muvaffaqiyatsiz" as "муваффақияциз" (t+s as ц),
'bemor' quotation marks as hard signs ("ъбеморъ"), and identifiers and formats in Cyrillic letters
("доcтор_ид", "аппровед", "CРОН_СЕCРЕТ", "ЙЙЙЙ-ММ-ДД", "ЖПГ, ПНГ").

Now every entry that carries Uzbek carries its written Cyrillic, no application module calls the
Latin-to-Cyrillic converter, and a Cyrillic reader's message is the written text, byte for byte.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from app.core import messages as catalogue
from app.core import uzbek_translit

APP = Path(__file__).resolve().parents[2] / "app"
_PLACEHOLDER = re.compile(r"\{[^}]*\}")
# What may stay in Latin letters inside Cyrillic copy: identifiers, API values, formats and acronyms.
_LATIN_ALLOWED = re.compile(
    r"[A-Za-z0-9]*_[A-Za-z0-9_]*(?:\[\])?|[A-Za-z]+\[\]|approved|validated|rejected|details|all|outgoing"
    r"|incoming|YYYY-MM-DD|ISO|ID|AI|JPG|PNG|WEBP|PDF|DOCX|DOC|MP4|MOV|GET|PUT|POST|PATCH|DELETE"
)
_LATIN_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_\[\]-]*")


def _uzbek_entries():
    for key, block in catalogue.MESSAGES.items():
        if "uz" in block:
            yield key, block


def test_every_message_with_uzbek_has_written_cyrillic():
    missing = [str(key) for key, block in _uzbek_entries() if not (block.get("uz-cyrl") or block.get("uz-Cyrl"))]
    assert missing == [], f"{len(missing)} message(s) carry Uzbek but no written Cyrillic: {missing[:10]}"


@pytest.mark.parametrize("key", [key for key, _ in _uzbek_entries()], ids=str)
def test_the_written_cyrillic_is_cyrillic_and_keeps_every_placeholder(key):
    block = catalogue.MESSAGES[key]
    cyrillic = block.get("uz-cyrl") or block.get("uz-Cyrl")
    assert sorted(_PLACEHOLDER.findall(cyrillic)) == sorted(_PLACEHOLDER.findall(block["uz"])), cyrillic
    latin_words = [w for w in _LATIN_WORD.findall(_PLACEHOLDER.sub(" ", cyrillic)) if not _LATIN_ALLOWED.fullmatch(w)]
    assert latin_words == [], (cyrillic, latin_words)
    # The converter's known wrong spellings are not in the written text.
    for wrong in ("ъбемор", "муваффақияциз", "функсия", "доcтор", "аппровед", "CРОН"):
        assert wrong not in cyrillic, cyrillic


def test_a_cyrillic_reader_reads_the_written_text_and_nothing_is_converted(monkeypatch):
    def converted(text):
        raise AssertionError(f"transliterated at runtime: {text!r}")

    monkeypatch.setattr(uzbek_translit, "latin_to_cyrillic", converted)
    for key, block in _uzbek_entries():
        expected = block.get("uz-cyrl") or block.get("uz-Cyrl")
        for tag in ("uz-Cyrl", "uz-cyrl", "uz_Cyrl"):
            assert catalogue.get_message(key, tag) == expected


def test_no_application_module_converts_fixed_copy_to_cyrillic():
    offenders = []
    for path in sorted(APP.rglob("*.py")):
        if "__pycache__" in path.parts or path == APP / "core" / "uzbek_translit.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and any(a.name == "latin_to_cyrillic" for a in node.names):
                offenders.append(f"{path.relative_to(APP.parent).as_posix()}:{node.lineno}")
            elif isinstance(node, ast.Attribute) and node.attr == "latin_to_cyrillic":
                offenders.append(f"{path.relative_to(APP.parent).as_posix()}:{node.lineno}")
    assert offenders == [], "runtime Latin-to-Cyrillic conversion of copy: " + ", ".join(offenders)


# --- U21 (requirements gap audit 2026-10-09; W4, I12): no silent locale fallback in notifications ---

from app.services import notification_templates as nt  # noqa: E402

READER_LOCALES = ("en", "ru", "uz", "uz-Cyrl")


def _registry_blocks():
    for key, entry in nt.TEMPLATES.items():
        for field in ("title", "body"):
            yield f"{key}.{field}", entry.get(field) or {}
    for vocab_key, vocab in nt.ACTION_LABELS.items():
        for raw, block in vocab.items():
            yield f"ACTION_LABELS.{vocab_key}.{raw}", block
    for code, block in nt._ESCALATION_CODE_LABELS.items():
        yield f"_ESCALATION_CODE_LABELS.{code}", block
    yield "_UNLABELLED_ESCALATION", nt._UNLABELLED_ESCALATION
    for event, block in nt._EVENT_TYPE_LABELS.items():
        yield f"_EVENT_TYPE_LABELS.{event}", block


def test_every_notification_block_carries_every_reader_locale_as_written_text():
    gaps = [f"{where}: {locale}" for where, block in _registry_blocks()
            for locale in READER_LOCALES if not (block.get(locale) or "").strip()]
    assert gaps == [], f"{len(gaps)} notification block(s) without a reader locale: {gaps[:10]}"


def test_an_unsupported_or_absent_language_is_served_in_the_default_and_recorded():
    nt.LOCALE_SUBSTITUTIONS.clear()
    assert nt._pick_lang("de") == "uz" and nt._pick_lang(None) == "uz"
    assert nt.LOCALE_SUBSTITUTIONS[("de", "uz", "unsupported")] == 1
    assert nt.LOCALE_SUBSTITUTIONS[("", "uz", "absent")] == 1
    # Spellings of a reader locale are that locale, not a substitution.
    for tag, served in (("uz_Cyrl", "uz-cyrl"), ("UZ-CYRL", "uz-cyrl"), ("uz-Latn", "uz"), ("ru-RU", "ru"),
                        ("en", "en")):
        assert nt._pick_lang(tag) == served
    assert sum(nt.LOCALE_SUBSTITUTIONS.values()) == 2


def test_a_block_without_the_served_locale_serves_the_stored_text_never_another_language(monkeypatch):
    nt.LOCALE_GAPS.clear()
    key = next(iter(nt.TEMPLATES))
    entry = dict(nt.TEMPLATES[key])
    entry["title"] = {k: v for k, v in entry["title"].items() if k != "ru"}
    monkeypatch.setitem(nt.TEMPLATES, key, entry)
    title, _ = nt.render(key, "ru", {}, fallback_title="stored title")
    assert title == "stored title", title
    assert nt.LOCALE_GAPS[(f"{key}.title", "ru")] == 1
    label = nt._localized_param_label({"en": "a", "uz": "b", "uz-Cyrl": "c"}, "ru", "raw")
    assert label == "raw" and nt.LOCALE_GAPS[("param_label", "ru")] == 1
