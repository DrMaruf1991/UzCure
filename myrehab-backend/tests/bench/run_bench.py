"""Run the offline three-call bench over the four-language corpus.

    python -m tests.bench.run_bench [--json out.json] [--check] [--write-baseline]

No provider, no network, no money. `--check` exits 1 when call counts or prompt
size drift from tests/bench/baselines/candidate_corpus.json; `--write-baseline`
rewrites that file, and only a deliberate commit of it moves the baseline.
"""

from __future__ import annotations

import argparse
import asyncio
import json

# Sets the environment the settings object requires, before any `app` import.
import tests.bench.env  # noqa: F401  — imported for its import-time environment

from tests.bench.candidate_corpus import BASELINE, drift, measure


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", dest="json_path")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--write-baseline", action="store_true")
    args = parser.parse_args()
    rows = asyncio.run(measure())
    for row in rows:
        print(
            f"{row['case_id']:<16} {row['language']:<7} words={row['case_words']:<5} "
            f"calls={row['physical_calls']:<3} in_chars={row['input_chars']:<8} {row['disposition']}"
        )
    if args.json_path:
        with open(args.json_path, "w", encoding="utf-8") as handle:
            json.dump(rows, handle, ensure_ascii=False, indent=2)
    if args.write_baseline:
        BASELINE.parent.mkdir(parents=True, exist_ok=True)
        BASELINE.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {BASELINE}")
    if args.check:
        problems = drift(rows, json.loads(BASELINE.read_text(encoding="utf-8")))
        for problem in problems:
            print("DRIFT", problem)
        return 1 if problems else 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
