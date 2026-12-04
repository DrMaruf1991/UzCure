#!/usr/bin/env python3
r"""CI secret-scan gate (value-based) + baseline generator.

Fails the build if any secret VALUE (by hash) found in git-tracked files is not
acknowledged in .secrets.baseline.

Reliability decisions (learned the hard way):
- The scan is forced to UTF-8 (PYTHONUTF8). detect-secrets otherwise reads files
  in the OS default encoding, so a Windows (cp1251) scan hashes non-ASCII text
  differently than CI (UTF-8) and the baseline can never match. UTF-8 everywhere
  makes hashes identical on every machine.
- The heuristic plugins (KeywordDetector, *HighEntropyString) are disabled. They
  produce essentially all false positives (UI/i18n strings, message text,
  random-looking IDs) and are the encoding-sensitive ones. The remaining
  format-specific detectors (AWS, GitHub, Stripe, Slack, OpenAI, JWT, private
  key, Azure, Basic Auth, ...) have ~zero false positives and catch real keys.
- ONE command (SCAN_CMD) both GENERATES the baseline (--write) and CHECKS it, so
  the two cannot drift.

Generate / refresh the baseline from the repo root (on the real repo, not a copy):
    python scripts/secret_scan_gate.py --write
then commit .secrets.baseline.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

BASELINE = Path(".secrets.baseline")
SCAN_CMD = [
    "detect-secrets", "scan",
    "--disable-plugin", "KeywordDetector",
    "--disable-plugin", "Base64HighEntropyString",
    "--disable-plugin", "HexHighEntropyString",
    "--exclude-files", r"\.secrets\.baseline$",
]


def _scan() -> dict:
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.run(SCAN_CMD, capture_output=True, text=True, encoding="utf-8", env=env)
    if proc.returncode != 0:
        sys.stderr.write("ERROR: detect-secrets scan failed:\n" + (proc.stderr or ""))
        raise SystemExit(2)
    return json.loads(proc.stdout)


def _hashes(results: dict) -> set[str]:
    return {i["hashed_secret"] for v in results.values() for i in v}


def write_baseline() -> int:
    data = _scan()
    BASELINE.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Wrote {BASELINE} ({len(_hashes(data.get('results', {})))} acknowledged findings).")
    return 0


def check() -> int:
    if not BASELINE.exists():
        sys.stderr.write(
            "ERROR: .secrets.baseline not found. Generate it from the repo root:\n"
            "  python scripts/secret_scan_gate.py --write\n"
        )
        return 2
    known = _hashes(json.loads(BASELINE.read_text(encoding="utf-8")).get("results", {}))
    current = _scan().get("results", {})
    new = [
        (f, i["type"], i.get("line_number"))
        for f, v in current.items()
        for i in v
        if i["hashed_secret"] not in known
    ]
    if new:
        print("FAIL: new secret(s) not acknowledged in .secrets.baseline.")
        print("If real: remove it and ROTATE the credential.")
        print("If a benign fixture: python scripts/secret_scan_gate.py --write  (then commit .secrets.baseline)")
        for f, t, ln in sorted(new):
            print(f"  {f}:{ln}  [{t}]")
        return 1
    print(f"OK: no new secrets ({len(known)} acknowledged in baseline).")
    return 0


def main(argv: list[str]) -> int:
    return write_baseline() if "--write" in argv else check()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
