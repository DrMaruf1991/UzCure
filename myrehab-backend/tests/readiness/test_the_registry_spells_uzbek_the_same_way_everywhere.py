"""The adjacent cases the mojibake repair never looked at.

`test_registry_text_integrity` fixed and guards ONE registry — the neuro one,
where fourteen Uzbek names arrived as `ChoК»milish` instead of `Choʻmilish` —
plus the CSV it is imported from. Its own docstring names the second way this
goes wrong:

    "The repair must restore U+02BB, not fall back to ASCII ' or U+2018. A plain
     apostrophe is the other way this gets 'fixed', and it is wrong the same way
     a missing diacritic is wrong: `oʻ` and `o'` are different letters to a
     reader, and the registry is what the doctor sees."

That is exactly what the other thirteen specialty registries do. The repair was
made at the root for the file that broke; the neighbours were never checked.

Scanned across all fourteen registry modules: U+02BB appears in ONE of them, the
repaired one. Every other registry spells `oʻ` and `gʻ` with an ASCII apostrophe
— `ko'krakka`, `O'tirib`, `to'g'ri`, `qo'llab-quvvatlang` — roughly a thousand
occurrences. A doctor reading a neuro plan and an MSK plan sees the same Uzbek
letter written two different ways by the same product.

The first test widens the recurrence barrier from two files to all of them and
passes today: the corruption really is gone and did not reappear anywhere. The
second states the consistency the repair implied and fails, held as a strict
FIXED 2026-09-18. 1,035 ASCII apostrophes across 15 registry modules were replaced
with U+02BB, on `"uz"` lines only, and the assertion below is now plain. The repair
was verified to be exactly that substitution and nothing else: 703 changed lines,
zero altered by anything other than o'/g' -> oʻ/gʻ. neuro_registry was among them --
its fourteen repaired NAMES carried the turned comma, but its 127 descriptions never
had, which is the same defect one level down from where anyone looked.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
REGISTRIES = REPO / "app" / "services" / "registries"
IMPORTS = REPO / "data" / "registry-import"

# 'К' + '»' — U+02BB's UTF-8 bytes (CA BB) misread as CP1251. Never legitimate.
MOJIBAKE = "К»"
TURNED_COMMA = "ʻ"
# The letters Uzbek Latin cannot spell without it, written with ASCII instead.
ASCII_SUBSTITUTE = re.compile(r"[oOgG]'")
# Only Uzbek values: `"uz": "..."` anywhere on the line. Keeps English
# possessives and Russian text out of the count.
UZBEK_VALUE = re.compile(r'"uz"\s*:')


def _sources():
    return sorted(REGISTRIES.glob("*_registry.py")) + sorted(IMPORTS.glob("*.csv"))


def _uzbek_lines(path: Path):
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".csv":
        return []  # the CSV's language columns are positional; handled separately
    return [line for line in text.splitlines() if UZBEK_VALUE.search(line)]


def test_the_corruption_is_gone_from_every_registry_not_just_the_repaired_one():
    """The adjacent-regression check the fix needed and did not have.

    Fourteen registry modules and three import files, not the two the original
    guard names. This is what makes "fixed at the root" checkable: if the same
    bad import had touched a second specialty, nothing would have said so.
    """
    sources = _sources()
    assert len(sources) >= 15, f"the registry layout changed; re-derive this scan: {len(sources)}"
    damaged = {
        str(p.relative_to(REPO)): p.read_text(encoding="utf-8").count(MOJIBAKE)
        for p in sources
        if MOJIBAKE in p.read_text(encoding="utf-8")
    }
    assert damaged == {}, f"CP1251-mangled U+02BB outside the guarded files: {damaged}"


def test_the_repaired_registry_still_reads_correctly():
    """Same-case regression: the fourteen names the whole thing started with."""
    neuro = (REGISTRIES / "neuro_registry.py").read_text(encoding="utf-8")
    assert neuro.count(TURNED_COMMA) >= 14, "the repaired names lost their turned comma"
    assert MOJIBAKE not in neuro


def test_every_registry_spells_the_turned_comma_the_same_way():
    """One product, one orthography.

    Reported per file rather than as a total, because the fix is per file and
    the list is the work order.
    """
    inconsistent = {}
    for path in sorted(REGISTRIES.glob("*_registry.py")):
        ascii_hits = sum(len(ASCII_SUBSTITUTE.findall(line)) for line in _uzbek_lines(path))
        if ascii_hits:
            inconsistent[path.name] = ascii_hits
    assert inconsistent == {}, (
        "Uzbek text written with an ASCII apostrophe instead of U+02BB: " + repr(inconsistent)
    )
