"""Release gate report (P4): every gate's artifacts hashed, gates checked in order.

    python ops/gates/gate_report.py pg-skips <junit.xml>...

`pg-skips` fails gate 5 when a test skipped for a reason that isn't on the
explicit allowlist below. Default is fail: a PostgreSQL gate that skips
something unaccounted for did not prove what it claims to prove, and a regex
naming known-bad wording (postgres, TEST_DATABASE_URL, ...) always misses the
next one. Only a reason known BY NAME to have nothing to do with PostgreSQL
is let through.
"""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

# Skip reasons known not to be a PostgreSQL gap. Every entry needs a
# justification: this list is read by humans deciding whether to add to it.
# Matched as a substring of the skip message, so exception detail after a
# ": " does not need to be repeated here.
#
# NOT allowlisted: "signing key unavailable in this environment"
# (tests/features/audit_chain/test_audit_chain.py) — that test is a
# tamper-evidence security check, not an environment gap gate 5 may wave
# through. Gate 5's environment must provide a throwaway audit-chain signing
# key (P4-T1 runner), reading MYREHAB_SIGNING_KEY_V1
# (app/services/audit_chain.py:397,404), so the test runs instead of skipping.
ALLOWLIST: tuple[tuple[str, str], ...] = (
    (
        "pgvector not available",
        "the pinned gate image is plain postgres:16, the same as ci.yml:152; "
        "pgvector is not part of the gate contract",
    ),
    (
        "needs at least one elapsed day this week",
        "tests/api/test_results_screen.py's calendar-arithmetic skip fires "
        "when today happens to be Monday; it never opens a database session",
    ),
    (
        "UZCURE_REPLAY_DIR",
        "tests/bench's replay-fixture skip (PHI-derived forensic records kept "
        "outside the repo); tests/bench is not one of gate 5's own test paths, "
        "so this is inert in production and kept only for the original fixture",
    ),
)


def _allowance(message: str) -> tuple[str, str] | None:
    """The allowlist entry (reason, justification) covering this message, if any."""
    for reason, justification in ALLOWLIST:
        if reason in message:
            return reason, justification
    return None


class GateReportError(Exception):
    """A junit file could not be read; the CLI reports this without a traceback."""


def _scan(junit_paths: list[Path]) -> tuple[list[str], list[tuple[str, str]]]:
    """(unexplained skips, known skips) across every testcase in the junit files.

    An unexplained skip is `"classname::name: message"`. A known skip is
    `("classname::name: message", justification)`. The junit files are
    written by the runner's own pytest invocations, never received from
    elsewhere, so the stdlib parser is adequate here.

    Raises GateReportError, naming the offending path, if a file is missing
    or not valid XML.
    """
    unexplained: list[str] = []
    known: list[tuple[str, str]] = []
    for path in junit_paths:
        try:
            root = ET.parse(path).getroot()
        except (OSError, ET.ParseError) as exc:
            raise GateReportError(f"cannot read junit file {path}: {exc}") from exc
        for case in root.iter("testcase"):
            skipped = case.find("skipped")
            if skipped is None:
                continue
            message = skipped.get("message", "")
            case_id = f"{case.get('classname')}::{case.get('name')}: {message}"
            allowed = _allowance(message)
            if allowed is None:
                unexplained.append(case_id)
            else:
                known.append((case_id, allowed[1]))
    return unexplained, known


def pg_skip_reasons(junit_paths: list[Path]) -> list[str]:
    """Every skipped testcase not covered by the allowlist — the gate failures."""
    unexplained, _known = _scan(junit_paths)
    return unexplained


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    skips = commands.add_parser("pg-skips")
    skips.add_argument("junit", nargs="+", type=Path)
    args = parser.parse_args(argv)

    try:
        unexplained, known = _scan(args.junit)
    except GateReportError as exc:
        print(f"gate_report pg-skips: {exc}", file=sys.stderr)
        return 2

    if known:
        print("Known skips (allowed):")
        for case_id, justification in known:
            print(f"  {case_id} -- {justification}")

    for reason in unexplained:
        print(f"PG SKIP {reason}")

    return 1 if unexplained else 0


if __name__ == "__main__":
    sys.exit(main())
