"""The same corruption the registry had, in the files the guard does not watch.

Fourteen Uzbek exercise names once read `ChoК»milish` where the physician wrote
`Choʻmilish`: U+02BB's UTF-8 bytes (CA BB) decoded as CP1251 and written back
out as UTF-8. The damage is silent -- the file stays valid UTF-8 and nothing
raises. That was repaired, and tests/readiness/test_registry_text_integrity.py
guards the byte pattern rather than the fourteen known names, so a future import
of different Uzbek words carrying the same corruption fails too.

It guards TWO FILES. The same corruption is in six others, under a different
character: `вЂ”` is an em-dash (U+2014, E2 80 94) that went through the identical
misdecode, and `в†’` is an arrow (U+2192). 69 sequences in all --

    52  app/main.py
     9  tests/services/test_nonadherence_alerts.py
     3  app/api/endpoints/support.py
     2  app/services/cached_evidence_store.py
     2  alembic/env.py
     1  app/services/ai_exercise_constraint.py

so the recurrence barrier does not recur: it was scoped to the one file the
original defect was found in, and the audit that placed it never asked where
else the same bytes had landed.

THE BLAST RADIUS IS SMALL, AND THAT IS A MEASUREMENT, NOT AN ASSUMPTION. Every
one of the 69 sits in a source comment, a docstring, or an operator log string.
The first two tests below prove the boundary at runtime: the served OpenAPI
document -- 1.18 million characters of it -- carries none, and neither do the
message and i18n catalogues. Nothing a patient, a doctor or an API consumer
reads is affected. What is affected is what an operator reads at 3am in
`[CRITICAL] LLM preflight FAILED вЂ” plan generation is misconfigured`.

That difference is why this is graded as hygiene against a barrier that was
drawn too narrowly, rather than as a second clinical text defect. The strict
xfail states the end position: one scan, whole tree, zero sequences. Closing it
turns the suite red and the registry rows get re-graded on purpose.

The two registry guards are excluded from the scan by name, because a test that
guards a byte pattern has to contain that byte pattern.

2026-10-09, CLOSED. The barrier scanned seven roots and seven suffixes, and matched
five literal patterns; the gate carried the whole-tree test as a strict xfail. Run over
every file of the assembled tree with a general detector (below), the corruption was in
more places than the list above: the em-dashes and arrows, a box-drawing rule
(`в”Ђ`, U+2500) and a warning emoji (`вљ пёЏ`, U+26A0 U+FE0F) the five patterns
could not see, and the CP1252 form of the same misdecode (`â€”`, `â†’`). The host
files are repaired byte for byte (each sequence re-encoded in its code page and decoded
as UTF-8): app/main.py (48), tests/services/test_nonadherence_alerts.py,
app/api/endpoints/support.py, app/services/background_scheduler.py,
app/services/audit_logger.py. app/main.py keeps one line, the one
host-integration/rc1-shutdown-drain.patch deletes at assembly (the patch must quote it
exactly); the scan reads only what a patch leaves. alembic/env.py,
app/models/rehab_plan.py and app/services/ai_exercise_constraint.py are engine-owned
(the engine overlay replaces them at assembly) and are repaired in the engine.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

# The five byte patterns the barrier started with. Kept as named examples; the detector
# below is general and finds every one of them (test_the_detector_sees_every_named_pattern).
MOJIBAKE = {
    "К»": "U+02BB turned comma (CA BB) — the original registry defect",
    "Кј": "U+02BC modifier apostrophe (CA BC)",
    "вЂ": "U+2018..201F quotes and dashes (E2 80 xx)",
    "в†": "U+2190..21FF arrows (E2 86 xx)",
    "в€": "U+2200..22FF mathematical operators (E2 88 xx)",
}


def _continuation(encoding: str) -> str:
    """What the UTF-8 continuation bytes 0x80..0xBF look like after a misdecode."""
    chars = []
    for byte in range(0x80, 0xC0):
        try:
            chars.append(bytes([byte]).decode(encoding))
        except UnicodeDecodeError:
            pass
    return re.escape("".join(chars))


# UTF-8 text decoded as a single-byte code page and written back as UTF-8. A candidate is
# the misdecoded form of a UTF-8 lead byte followed by its continuation bytes; it counts
# only if re-encoding it in that code page yields valid UTF-8 again, which is what makes
# it corruption rather than text. Two-byte CP1251 sequences are matched only for the
# turned comma/apostrophe (U+02BB/U+02BC): every other two-byte form ("Кў", "Сў") is
# ordinary Uzbek Cyrillic, which this tree is full of and must never flag. Measured on the
# assembled tree 2026-10-09: the general two-byte rule flags thousands of real Uzbek words;
# this one flags only corruption.
_C1251, _C1252 = _continuation("cp1251"), _continuation("cp1252")
_CANDIDATES = {
    "cp1251": re.compile(rf"[а-п][{_C1251}]{{2}}|[р-ф][{_C1251}]{{3}}|К[»ј]"),
    "cp1252": re.compile(rf"[à-ï][{_C1252}]{{2}}|[ð-ô][{_C1252}]{{3}}"
                         rf"|[Â-ß][{_C1252}]"),
}


def _sequences(text: str) -> list[str]:
    found = []
    for encoding, pattern in _CANDIDATES.items():
        for match in pattern.finditer(text):
            try:
                match.group(0).encode(encoding).decode("utf-8")
            except UnicodeError:
                continue
            found.append(match.group(0))
    return found


def _count(text: str) -> int:
    return len(_sequences(text))


# A file may hold corrupted bytes on purpose only when the corruption is its subject.
EXEMPT = {
    # The guards contain the patterns they guard.
    "tests/readiness/test_registry_text_integrity.py",
    "tests/readiness/test_the_registry_spells_uzbek_the_same_way_everywhere.py",
    "tests/readiness/test_the_mojibake_guard_covers_the_tree.py",
    # Inputs whose repair or detection is the test: a CP1252-misdecoded upload filename
    # that normalize_upload_filename must restore, and a captured corrupted exercise name
    # the language self-report must flag as the wrong script.
    "tests/api/test_document_upload_endpoint.py",
    "tests/features/plan_generation/test_language_self_report_boundary.py",
}
_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
              ".venv", "venv", "htmlcov"}


def _tree():
    """Every file of the tree: no root list, no suffix list (the old barrier's blind spot)."""
    for directory, dirs, names in os.walk(REPO):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
        for name in names:
            yield Path(directory) / name


def _text_of(path: Path):
    try:
        return path.read_bytes().decode("utf-8")
    except (UnicodeDecodeError, OSError):
        return None  # not UTF-8 text (images, archives): nothing to misdecode


def _scan_tree() -> dict[str, int]:
    found: dict[str, int] = {}
    for path in _tree():
        relative = path.relative_to(REPO).as_posix()
        if relative in EXEMPT:
            continue
        text = _text_of(path)
        if text is None:
            continue
        if path.suffix == ".patch":
            # A patch quotes the bytes it removes ("-" lines) exactly as its target holds
            # them; what it leaves in the tree is its context and "+" lines.
            text = "\n".join(line for line in text.splitlines() if not line.startswith("-"))
        hits = _count(text)
        if hits:
            found[relative] = hits
    return found


class TestNothingCorruptedReachesAReader:
    """The boundary that makes this hygiene rather than a clinical text defect."""

    def test_the_served_api_document_is_clean(self):
        from app.main import app

        served = json.dumps(app.openapi(), ensure_ascii=False)
        assert len(served) > 100_000, "the OpenAPI document looks empty; nothing was scanned"
        offenders = {p: served.count(p) for p in MOJIBAKE if p in served}
        assert not offenders, (
            f"the publicly served API document carries mojibake: {offenders}"
        )

    def test_the_message_and_locale_catalogues_are_clean(self):
        catalogues = [
            p
            for p in (REPO / "app").rglob("*")
            if p.is_file()
            and "__pycache__" not in p.parts
            and p.suffix in {".json", ".py"}
            and (p.suffix == ".json" or p.stem.startswith(("messages", "i18n")))
        ]
        assert catalogues, "no message catalogues found; the scan is looking nowhere"
        offenders = {}
        for path in catalogues:
            text = path.read_text(encoding="utf-8")
            if _count(text):
                offenders[path.relative_to(REPO).as_posix()] = _count(text)
        assert not offenders, f"user-facing catalogues carry mojibake: {offenders}"


class TestTheScanItselfWorks:
    def test_the_scan_reaches_the_tree(self):
        """Guards the barrier from passing because it scanned nothing."""
        scanned = sum(1 for path in _tree() if _text_of(path) is not None)
        assert scanned > 1000, f"only {scanned} files scanned"

    def test_the_detector_sees_every_named_pattern_and_spares_uzbek_cyrillic(self):
        for sample in ("ChoК»milish", "oК»g", "вЂ” dash", "в†’ arrow", "в€’ minus",
                       "[CRON] вљ пёЏ", "â€” cp1252 dash", "Ð Ð°Ð¸Ð¼"):
            assert _count(sample), sample
        for sample in ("Кўп маротаба", "Сўнг", "Тўғри", "Ўзбекистон", "Раимназаров", "Choʻmilish",
                       "em — dash", "→", "«Дом»"):
            assert not _count(sample), sample

    def test_the_patterns_still_match_the_original_defect(self):
        """`ChoК»milish` is the exact corruption the registry carried."""
        assert _count("ChoК»milish") == 1


class TestTheBarrierCoversTheWholeTree:
    def test_no_file_in_the_tree_carries_mojibake(self):
        found = _scan_tree()
        assert not found, (
            f"{sum(found.values())} mojibake sequence(s) in {len(found)} file(s): "
            + ", ".join(f"{path}={n}" for path, n in sorted(found.items(), key=lambda kv: -kv[1]))
        )
