"""The registry's Uzbek exercise names survive the trip from CSV to doctor.

Fourteen names in the neuro registry read `ChoК»milish` where the physician
wrote `Choʻmilish`. U+02BB MODIFIER LETTER TURNED COMMA — the letter in `oʻ`
and `gʻ`, which Uzbek Latin cannot spell without — is two bytes in UTF-8,
CA BB. Something decoded those bytes as CP1251, where CA is `К` and BB is `»`,
and wrote the result back out as UTF-8. The damage is silent: the file is still
valid UTF-8, nothing raises, and the name reaches the doctor misspelled.

This guards the BYTE PATTERN, not the fourteen known names, because the next
import of a file with an `oʻ` in it would reintroduce the same corruption under
different words. It covers the registry module AND the CSV it is imported from:
repairing only the module leaves the next import to undo the repair.
"""

from __future__ import annotations

from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

# 'К' + '»' — U+02BB's UTF-8 bytes (CA BB) read as CP1251. The sequence is not
# Uzbek, Russian or English text in any encoding; its presence is always damage.
MOJIBAKE = "К»"

# S9c (2026-10-11): app/services/registries/neuro_registry.py was the Python registry this
# scanned; it is deleted. The registry's text is the reviewed catalogue the database is
# provisioned from, scanned here beside the legacy import file.
SOURCES = [
    REPO / "data" / "registry-import" / "exercise_registry_v5_2461.csv",
    REPO / "data" / "registry-import" / "exercise_registry_1473.csv",
]


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: p.name)
def test_no_cp1251_mojibake_in_registry_text(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    if MOJIBAKE not in text:
        return
    lines = [
        f"{n}: {line.strip()[:110]}"
        for n, line in enumerate(text.splitlines(), 1)
        if MOJIBAKE in line
    ]
    pytest.fail(
        f"{path.relative_to(REPO)} carries {text.count(MOJIBAKE)} CP1251-mangled "
        f"U+02BB sequence(s); 'К»' must read 'ʻ':\n  " + "\n  ".join(lines)
    )


def test_uzbek_latin_names_use_the_real_turned_comma() -> None:
    """The repair must restore U+02BB, not fall back to ASCII ' or U+2018.

    A plain apostrophe is the other way this gets 'fixed', and it is wrong the
    same way a missing diacritic is wrong: `oʻ` and `o'` are different letters
    to a reader, and the registry is what the doctor sees.
    """
    text = SOURCES[0].read_text(encoding="utf-8")
    assert "ʻ" in text, (
        "no U+02BB anywhere in the reviewed catalogue — the Uzbek names that need "
        "`oʻ`/`gʻ` have either been lost or flattened to ASCII apostrophes"
    )
