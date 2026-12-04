#!/usr/bin/env python3
"""Reproduce the production generation baseline (spec §2.2) from App Insights.

    python ops/generation_baseline.py --start 2026-09-03T00:00:00Z --end 2026-09-12T00:00:00Z
    python ops/generation_baseline.py --marker <new_job_start_log> --start ... --end ...

One job is every trace that shares an operation_Id with the job-start marker
(`structured_case_built` on the incumbent pipeline). Reads telemetry only: no
database, and no clinical text leaves App Insights (the query projects counts,
costs, shares and failure codes).
"""

from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import subprocess
from typing import Any

APP_ID = "28ca4516-c0ad-4608-b6c4-1c4e53210d8f"
ROLE = "myrehab-api"
# ponytail: a job is Cyrillic-script when over half its letters are Cyrillic;
# production cases measure either ~0.9 or 0.00, so any cut in between agrees.
CYRILLIC_SHARE = 0.5

_KQL = """
let jobs = traces
| where cloud_RoleName == '{role}' and message startswith '{marker}'
| extend cyr=todouble(extract('cyrillic_share=([0-9.]+)',1,message)), words=toint(extract('words=([0-9]+)',1,message))
| summarize start=min(timestamp), cyr=max(cyr), words=max(words) by operation_Id;
traces
| where cloud_RoleName == '{role}' and operation_Id in ((jobs | project operation_Id))
| extend k=extract('^([A-Za-z0-9_]+)',1,message)
| summarize t0=min(timestamp), t1=max(timestamp),
    calls=countif(k=='openai_responses_call'),
    cost=sum(todouble(extract('cost_usd=([0-9.]+)',1,message))),
    pubmed=countif(message startswith '[PubMedService]'),
    done=countif(k=='plan_v2_job_done'),
    held=countif(k=='plan_v2_job_needs_clinician_input'),
    term=countif(k=='plan_generation_terminal_failure'),
    fcode=take_anyif(extract('code=([A-Za-z_:]+)',1,message), k=='plan_generation_terminal_failure')
    by operation_Id
| join kind=inner jobs on operation_Id
| extend wall_s=(t1 - t0) / 1s
"""


def marker(value: str) -> str:
    """A log-line prefix, never KQL: it is spliced between single quotes."""
    if not re.fullmatch(r"[A-Za-z0-9_]+", value):
        raise argparse.ArgumentTypeError(f"not a log-line prefix: {value!r}")
    return value


def kql(job_marker: str, role: str = ROLE) -> str:
    return _KQL.format(role=role, marker=marker(job_marker))


def rows(result: dict[str, Any]) -> list[dict[str, Any]]:
    """`az monitor app-insights query` JSON -> one dict per job."""
    table = result["tables"][0]
    names = [column["name"] for column in table["columns"]]
    return [dict(zip(names, row)) for row in table["rows"]]


def pct(values: list[float], p: float) -> float:
    """Exact nearest-rank percentile: index ceil(p/100*n)-1 of the sorted values.

    KQL's percentile()/percentiles() is approximate (sketch-based), not this.
    On small or skewed samples (the 37-job §2.2 window) the two can differ by
    a cell or two.
    """
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p / 100 * len(ordered)) - 1)]


def outcome(job: dict[str, Any]) -> str:
    if job["done"]:
        return "plan"
    if job["held"]:
        return "held"
    if job["term"]:
        return job.get("fcode") or "terminal_failure"
    return "no_terminal_trace"


def _column(jobs: list[dict[str, Any]]) -> list[str]:
    if not jobs:
        return ["0/0", "-", "-", "-", "-"]
    produced = sum(1 for job in jobs if outcome(job) == "plan")
    calls = [job["calls"] for job in jobs]
    wall = [job["wall_s"] for job in jobs]
    cost = [job["cost"] or 0.0 for job in jobs]
    pubmed = sum(job["pubmed"] for job in jobs) / len(jobs)
    return [
        f"{produced}/{len(jobs)} ({100 * produced / len(jobs):.0f} %)",
        f"{pct(calls, 50):.0f} / {pct(calls, 90):.0f} / {max(calls):.0f}",
        f"{pct(wall, 50):.0f} / {pct(wall, 90):.0f} / {max(wall):.0f} s",
        f"${pct(cost, 50):.2f}",
        f"{pubmed:.0f}",
    ]


def report(jobs: list[dict[str, Any]]) -> str:
    cyrillic = [job for job in jobs if (job["cyr"] or 0.0) > CYRILLIC_SHARE]
    latin = [job for job in jobs if (job["cyr"] or 0.0) <= CYRILLIC_SHARE]
    columns = [_column(jobs), _column(cyrillic), _column(latin)]
    labels = [
        "Plan produced",
        "Physical LLM calls, p50 / p90 / max",
        "Wall clock, p50 / p90 / max",
        "Cost, p50 per job",
        "PubMed searches per job",
    ]
    lines = [
        "| Metric | All | Cyrillic-script input (ru / uz-Cyrl) | Latin / English input |",
        "|---|---|---|---|",
    ]
    for index, label in enumerate(labels):
        lines.append(f"| {label} | " + " | ".join(column[index] for column in columns) + " |")
    mix: dict[str, int] = {}
    for job in jobs:
        if outcome(job) != "plan":
            mix[outcome(job)] = mix.get(outcome(job), 0) + 1
    ordered = sorted(mix.items(), key=lambda item: (-item[1], item[0]))
    failures = ", ".join(f"{name} {count}" for name, count in ordered)
    lines.append("")
    lines.append(f"Failure mix: {failures or 'none'}")
    return "\n".join(lines)


def _az(*args: str) -> Any:
    exe = shutil.which("az")
    if not exe:
        raise RuntimeError("azure-cli not found")
    proc = subprocess.run(
        [exe, *args, "-o", "json"], capture_output=True, text=True, timeout=300
    )
    if proc.returncode != 0:
        raise RuntimeError(f"az {' '.join(args[:4])} failed: {proc.stderr.strip()[:300]}")
    return json.loads(proc.stdout or "null")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--start", required=True, help="ISO-8601 UTC, e.g. 2026-09-03T00:00:00Z")
    ap.add_argument("--end", required=True, help="ISO-8601 UTC, exclusive")
    ap.add_argument(
        "--marker", type=marker, default="structured_case_built", help="job-start log prefix"
    )
    ap.add_argument("--app", default=APP_ID, help="App Insights appId")
    args = ap.parse_args(argv)
    result = _az(
        "monitor", "app-insights", "query",
        "--app", args.app,
        "--analytics-query", kql(args.marker),
        "--start-time", args.start,
        "--end-time", args.end,
    )
    jobs = rows(result)
    print(f"jobs={len(jobs)} window={args.start}..{args.end} marker={args.marker}")
    print(report(jobs))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
