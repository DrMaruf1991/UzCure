#!/usr/bin/env python3
r"""Targeted gate for the credential shapes that actually got committed here.

WHY A SECOND SCANNER. scripts/secret_scan_gate.py runs detect-secrets with
KeywordDetector and the high-entropy plugins DISABLED. That is the right call --
they flag UI copy, i18n strings and random-looking ids by the hundred, and they
are encoding-sensitive. But it is also precisely why the real leaks were missed:

  * six account passwords, as plain literals in seed_test_users.py and two
    PowerShell suites -- a KeywordDetector-shaped finding;
  * an Azure Postgres connection string, password and all, in the disaster
    recovery runbook. Anyone who could read the DR document could reach the
    database it exists to protect.

detect-secrets stayed green on all of it. So this gate does not try to be a
general secret scanner. It knows the handful of shapes THIS repository has
actually leaked, and it has close to zero false positives because every pattern
is anchored to something specific: a real vendor key length, a real production
hostname, or a real account password.

DESIGN RULES
  * Match on PRODUCTION shape, not on the generic prefix. `sk-ant-test` in a
    fixture is not a leak; a 100+ character Anthropic key is. Getting this wrong
    in either direction is expensive -- a noisy gate gets disabled, and a lax one
    is decoration.
  * Never print a matched value. Report file, line, and the rule that fired.
  * Skip the paths where placeholders legitimately live, and say why.

Usage:
    python scripts/check_committed_secrets.py            # scan tracked files
    python scripts/check_committed_secrets.py --staged   # scan staged changes
Exit 1 on any finding.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

# Paths where a placeholder-shaped string is expected and harmless.
SKIP_DIRS = {
    ".git",
    "node_modules",
    "dist",
    "build",
    "__pycache__",
    ".venv",
    "venv",
    ".hypothesis",
    ".pytest_cache",
    "coverage",
    ".mypy_cache",
    ".ruff_cache",
}
SKIP_SUFFIXES = {
    ".min.js",
    ".map",
    ".lock",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".ico",
    ".pdf",
    ".woff",
    ".woff2",
    ".ttf",
    ".zip",
    ".webp",
}
# This file necessarily contains the patterns it looks for.
SELF = "scripts/check_committed_secrets.py"
# Vendored third-party bundles produce base64 blobs that resemble keys.
SKIP_PATH_SUBSTRINGS = ("static/swagger/", "remixicon", "/locales/")

# Hosts that are NOT production: a DSN pointing at these is a fixture.
#
# Matched EXACTLY, never as a substring. A substring test is what made the first
# version of this gate useless: "myrehab-pg.postgres.database.azure.com" contains
# "postgres", so every real Azure endpoint — the precise thing this rule exists to
# catch — was classified as a fixture and skipped. Single-label hosts are handled
# separately by the fully-qualified check.
PLACEHOLDER_HOSTS = frozenset(
    {
        "localhost",
        "127.0.0.1",
        "0.0.0.0",
        "db.internal",
        "example.com",
        "db.example.com",
        "host.docker.internal",
    }
)
PLACEHOLDER_SUFFIXES = (".example.com", ".test", ".local", ".invalid", ".localhost")


class Rule:
    def __init__(self, name: str, pattern: str, why: str, validate=None):
        self.name = name
        self.rx = re.compile(pattern)
        self.why = why
        self.validate = validate


def _real_anthropic(m: re.Match) -> bool:
    # Fixtures use short stubs ("sk-ant-test"); a live key is ~100+ chars.
    return len(m.group(0)) >= 80


def _real_dsn(m: re.Match) -> bool:
    host = (m.group("host") or "").lower()
    pw = m.group("pw") or ""
    # A single-label host is always a fixture: "h", "db", "postgres", "localhost".
    # Real database endpoints are fully qualified. Testing for a dot is far more
    # robust than maintaining a list of every placeholder name someone might
    # invent, which is a list that is wrong the moment a new fixture appears.
    if "." not in host:
        return False
    if host in PLACEHOLDER_HOSTS or host.endswith(PLACEHOLDER_SUFFIXES):
        return False
    # A templated password is the documented remediation, not a leak.
    if (
        pw.startswith("<")
        or pw.startswith("$")
        or pw.startswith("{")
        or "REDACT" in pw.upper()
    ):
        return False
    return True


RULES = [
    Rule(
        "live-postgres-dsn",
        # The password is matched GREEDILY. A non-greedy match stops at the
        # first '@', which for a password containing '@' (entirely legal, and
        # present in a real fixture here) reads the rest of the password as the
        # hostname -- so a localhost fixture looked like a production DSN. Greedy
        # takes the LAST '@' before something hostname-shaped, which is correct.
        r"postgresql(?:\+\w+)?://(?P<user>[A-Za-z0-9_]+):(?P<pw>[^\s\"']+)@(?P<host>[A-Za-z0-9\.\-]+)",
        "a connection string with an embedded password for a non-placeholder host",
        _real_dsn,
    ),
    Rule(
        "anthropic-api-key",
        r"sk-ant-[A-Za-z0-9_\-]{20,}",
        "a production-length Anthropic API key",
        _real_anthropic,
    ),
    Rule(
        "openai-api-key",
        r"sk-proj-[A-Za-z0-9_\-]{40,}",
        "a production-length OpenAI API key",
    ),
    Rule("google-api-key", r"AIza[A-Za-z0-9_\-]{33,}", "a Google API key"),
    Rule("deepseek-api-key", r"\bsk-[a-f0-9]{32}\b", "a DeepSeek API key"),
    Rule(
        "seeded-account-password",
        r"[A-Z][a-z]{2,}1991@",
        "a seeded QA account password literal (these were committed and are compromised)",
    ),
    Rule(
        "private-key-block",
        r"-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----",
        "an embedded private key",
    ),
]


def _tracked_files() -> list[Path]:
    out = subprocess.run(["git", "ls-files"], capture_output=True, text=True).stdout
    return [Path(p) for p in out.splitlines() if p.strip()]


def _staged_files() -> list[Path]:
    out = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACM"],
        capture_output=True,
        text=True,
    ).stdout
    return [Path(p) for p in out.splitlines() if p.strip()]


def _skip(p: Path) -> bool:
    posix = p.as_posix()
    if posix == SELF:
        return True
    if any(part in SKIP_DIRS for part in p.parts):
        return True
    if p.suffix.lower() in SKIP_SUFFIXES:
        return True
    return any(s in posix for s in SKIP_PATH_SUBSTRINGS)


def scan(paths: list[Path]) -> list[tuple[str, int, str, str]]:
    findings = []
    for p in paths:
        if _skip(p) or not p.is_file():
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for rule in RULES:
            for m in rule.rx.finditer(text):
                if rule.validate and not rule.validate(m):
                    continue
                line = text.count("\n", 0, m.start()) + 1
                findings.append((p.as_posix(), line, rule.name, rule.why))
    return findings


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--staged", action="store_true", help="scan staged changes only")
    args = ap.parse_args()

    paths = _staged_files() if args.staged else _tracked_files()
    findings = scan(paths)

    if not findings:
        print(
            f"check-committed-secrets OK — {len(paths)} files, {len(RULES)} rules, 0 findings"
        )
        return 0

    print("check-committed-secrets FAILED\n")
    print("A credential shape known to have leaked from this repository was found.")
    print("VALUES ARE NOT PRINTED. Location and rule only:\n")
    for path, line, name, why in findings:
        print(f"  {path}:{line}")
        print(f"      rule: {name} — {why}")
    print("\nRemove the value and read it from the environment or the approved")
    print("secret store. If this is genuinely a placeholder, make that obvious")
    print("(<ANGLE-BRACKETS>, $ENV_VAR, or a localhost host) rather than widening")
    print("the rule — a gate that learns to ignore real shapes stops working.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
