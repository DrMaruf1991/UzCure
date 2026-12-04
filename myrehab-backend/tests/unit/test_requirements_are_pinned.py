"""Guard: every dependency must be pinned to an exact version.

WHY THIS EXISTS (MYREHAB_DEFECT_LEDGER D-07). `anthropic>=0.87.0,<1.0.0` let two
builds of the SAME commit install different SDK versions with different behaviour:
`anthropic.OverloadedError` is absent in 0.98.1 and present in 0.117.0, and both
satisfy that range. The consequences were not theoretical:

- The LLM error path behaved differently depending on which version a build
  happened to resolve.
- A local checkout silently diverged from CI. pip does not upgrade an
  already-satisfying version, so a stale 0.98.1 env stayed stale through
  `pip install -r requirements-dev.txt` — and reproduced a crash that production
  did not have. Hours were spent root-causing a defect that only existed locally.

`Pillow>=12.2.0` and `pytesseract>=0.3.10` were worse: open-ended, so any rebuild
could pull a new major with no code change at all.

An image built from a range is not reproducible: rebuilding a commit months later
can produce different runtime behaviour with an identical git SHA, which defeats
the commit-SHA deploy gate — it proves WHICH COMMIT is serving, not which
dependency set. Exact pins are what make that gate meaningful.

Upgrades stay deliberate: bump the pin in a PR, where CI runs against the new
version and the diff records the decision.
"""

from __future__ import annotations

import pathlib
import re

import pytest

_BACKEND = pathlib.Path(__file__).resolve().parents[2]
_FILES = ("requirements.txt", "requirements-dev.txt")

# A requirement line: name, optional [extras], then the specifier.
_REQ = re.compile(r"^\s*(?P<name>[A-Za-z0-9._-]+)\s*(?P<extras>\[[^\]]*\])?\s*(?P<spec>.*)$")


def _requirement_lines(path: pathlib.Path):
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        # pip options / includes / VCS+local installs are not version specifiers
        if line.startswith("-") or "://" in line:
            continue
        yield lineno, line


@pytest.mark.parametrize("filename", _FILES)
def test_every_requirement_is_exactly_pinned(filename):
    path = _BACKEND / filename
    if not path.exists():
        pytest.skip(f"{filename} not present")

    offenders: list[str] = []
    checked = 0

    for lineno, line in _requirement_lines(path):
        m = _REQ.match(line)
        if not m:
            continue
        spec = m.group("spec").strip()
        checked += 1
        # Exactly one specifier, and it must be ==. Reject >=, <=, >, <, ~=, !=,
        # compound ranges, and bare names with no version at all.
        if not re.fullmatch(r"==\s*[A-Za-z0-9][A-Za-z0-9._+!-]*", spec):
            offenders.append(f"{filename}:{lineno}  {line}")

    assert checked > 0, f"no requirements parsed from {filename} — is the guard still wired up?"
    assert not offenders, (
        "Dependency not pinned to an exact version. A range lets two builds of the "
        "same commit install different code, and lets local envs silently diverge "
        "from CI (pip never upgrades an already-satisfying version). Pin with '==' "
        "and bump deliberately in a PR. Offenders:\n  " + "\n  ".join(offenders)
    )


def test_anthropic_pin_is_exact_and_matches_installed():
    """The specific regression behind D-07, asserted end-to-end.

    Pinning is only worth anything if the installed SDK actually matches the pin —
    otherwise the local env is lying about what production runs, which is exactly
    how D-02 was misdiagnosed.
    """
    anthropic = pytest.importorskip("anthropic")
    text = (_BACKEND / "requirements.txt").read_text(encoding="utf-8")
    m = re.search(r"^anthropic==([0-9][^\s#]*)", text, re.MULTILINE)
    assert m, "anthropic must be pinned with '==' in requirements.txt"
    pinned = m.group(1)
    assert anthropic.__version__ == pinned, (
        f"installed anthropic {anthropic.__version__} != pinned {pinned}. "
        "Run: pip install -r requirements.txt  (pip does NOT downgrade/upgrade an "
        "already-satisfying version on its own, which is how a stale local env "
        "silently diverges from CI and production)"
    )
