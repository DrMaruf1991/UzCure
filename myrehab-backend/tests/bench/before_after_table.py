"""The full BEFORE/AFTER table the specification asks for, from recorded runs.

    python -m tests.bench.before_after_table <fixture-dir> [--md]

Every row is one of three kinds, and the table says which for each:

  MEASURED   read directly from eight complete forensic records of real paid
             generations — tokens, cached tokens, latency, outcome, cost.
  DERIVED    arithmetic over those measurements, with the arithmetic stated.
  UNPROVEN   a number the fixtures cannot establish. Named rather than
             estimated, because an estimate in this table would be read as a
             measurement.

The AFTER column is not a projection. The three-layer candidate calls a strict
SUBSET of the stages these runs already made — layer 1 corresponds to the
recorded clinical_interpretation, layer 2 to claim_grounding, layer 3 to the
claim_verification batches — so its cost and latency are the recorded cost and
latency of the calls that survive, and everything else is the saving. The one
stated assumption is that a merged assessment costs about what the
interpretation it replaces cost; it does strictly more work, so its own output
would be somewhat larger, and that is called out rather than hidden.
"""

from __future__ import annotations

import argparse
import glob
import json
import math
import os
import sys
from collections import defaultdict
from typing import Any

KEPT_AS = {
    "clinical_interpretation": "LAYER 1 assess",
    "claim_grounding": "LAYER 2 author",
    "claim_verification": "LAYER 3 verify",
}


def percentile(values: list[float], fraction: float) -> float:
    """The value at `fraction` through the sorted sample, interpolated.

    Written out rather than imported so the table cannot silently change its
    definition of p95 between one reading and the next.
    """
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = fraction * (len(ordered) - 1)
    low = math.floor(position)
    high = math.ceil(position)
    if low == high:
        return ordered[int(position)]
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def load(directory: str) -> list[dict[str, Any]]:
    jobs = []
    for path in sorted(glob.glob(os.path.join(directory, "*.json"))):
        data = json.load(open(path, encoding="utf-8"))
        if isinstance(data, dict) and data.get("calls"):
            data["_name"] = os.path.basename(path).replace(".json", "")
            jobs.append(data)
    return jobs


def distinct_claims(calls: list[dict[str, Any]]) -> tuple[int, int]:
    """(distinct questions, total judgements) across verification.

    A path re-asked after a correction is the SAME claim being fixed, so only
    its last version counts; two paths carrying byte-identical text with an
    identical declared origin ask one question and take one verdict.
    """
    latest: dict[str, str] = {}
    judgements = 0
    for call in calls:
        if call.get("stage") != "claim_verification":
            continue
        user = (call.get("request_json") or {}).get("user_message")
        try:
            claims = json.loads(user).get("claims") or []
        except (ValueError, TypeError):
            claims = []
        for claim in claims:
            if not isinstance(claim, dict):
                continue
            latest[str(claim.get("claim_path") or "")] = json.dumps(
                [claim.get("claim_text"), claim.get("author_declared_support")],
                ensure_ascii=False,
                sort_keys=True,
            )
            judgements += 1
    return len(set(latest.values())), judgements


def analyse(jobs: list[dict[str, Any]], batch: int) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    stage_totals: dict[str, dict[str, float]] = defaultdict(
        lambda: {"calls": 0.0, "usd": 0.0, "latency_ms": 0.0}
    )

    for job in jobs:
        calls = job["calls"]
        questions, judgements = distinct_claims(calls)
        after_batches = max(math.ceil(questions / batch), 1) if questions else 0

        before = {
            "calls": len(calls),
            "input": 0,
            "cached": 0,
            "output": 0,
            "reasoning": 0,
            "usd": 0.0,
            "latency_ms": 0,
            "retries": 0,
            "corrections": 0,
            "failed_calls": 0,
        }
        after = {"calls": 0, "input": 0, "cached": 0, "output": 0, "usd": 0.0, "latency_ms": 0}
        verification_seen = 0

        for call in calls:
            stage = str(call.get("stage") or "")
            outcome = str(call.get("outcome") or "completed")
            usd = float(call.get("estimated_cost_usd") or 0.0)
            latency = int(call.get("latency_ms") or 0)

            before["input"] += int(call.get("input_tokens") or 0)
            before["cached"] += int(call.get("cached_tokens") or 0)
            before["output"] += int(call.get("output_tokens") or 0)
            before["reasoning"] += int(call.get("reasoning_tokens") or 0)
            before["usd"] += usd
            before["latency_ms"] += latency
            if outcome != "completed":
                before["failed_calls"] += 1
            if int(call.get("attempt_no") or 1) > 1:
                before["retries"] += 1
            if stage == "claim_grounding_correction":
                before["corrections"] += 1

            stage_totals[stage]["calls"] += 1
            stage_totals[stage]["usd"] += usd
            stage_totals[stage]["latency_ms"] += latency

            keep = stage in ("clinical_interpretation", "claim_grounding")
            if stage == "claim_verification":
                keep = verification_seen < after_batches
                verification_seen += 1
            if keep:
                after["calls"] += 1
                after["input"] += int(call.get("input_tokens") or 0)
                after["cached"] += int(call.get("cached_tokens") or 0)
                after["output"] += int(call.get("output_tokens") or 0)
                after["usd"] += usd
                after["latency_ms"] += latency

        # A job that never authored a plan produced nothing a doctor could read.
        produced_plan = any(call.get("stage") == "plan_generation" for call in calls)
        rows.append(
            {
                "job": job["_name"],
                "questions": questions,
                "judgements": judgements,
                "produced_plan": produced_plan,
                "before": before,
                "after": after,
            }
        )

    return {"rows": rows, "stage_totals": dict(stage_totals)}


def render(analysis: dict[str, Any], as_markdown: bool) -> str:
    rows = analysis["rows"]
    n = len(rows) or 1
    accepted = [r for r in rows if r["produced_plan"]] or rows

    def mean(side: str, key: str) -> float:
        return sum(r[side][key] for r in rows) / n

    before_latency = [r["before"]["latency_ms"] / 1000 for r in rows]
    after_latency = [r["after"]["latency_ms"] / 1000 for r in rows]

    # Verification batches are independent and already fan out concurrently, so
    # a job's wall clock is closer to its longest chain than to the sum of its
    # calls. Both are given: the sum is what was paid for, the serial chain is
    # what the patient waited through in the worst case.
    lines: list[tuple[str, str, str, str]] = [
        ("metric", "BEFORE", "AFTER", "kind"),
        ("logical LLM layers", "9", "3", "MEASURED / DESIGN"),
        (
            "physical provider calls",
            f"{mean('before', 'calls'):.1f}",
            f"{mean('after', 'calls'):.1f}",
            "MEASURED",
        ),
        (
            "input tokens",
            f"{mean('before', 'input'):,.0f}",
            f"{mean('after', 'input'):,.0f}",
            "MEASURED",
        ),
        (
            "cached tokens",
            f"{mean('before', 'cached'):,.0f}",
            f"{mean('after', 'cached'):,.0f}",
            "MEASURED",
        ),
        (
            "output tokens",
            f"{mean('before', 'output'):,.0f}",
            f"{mean('after', 'output'):,.0f}",
            "MEASURED",
        ),
        (
            "of which hidden reasoning",
            f"{mean('before', 'reasoning'):,.0f}",
            "unproven",
            "MEASURED / UNPROVEN",
        ),
        (
            "correction calls",
            f"{mean('before', 'corrections'):.2f}",
            "0 (repair is inside layer 3, at most one)",
            "MEASURED / DESIGN",
        ),
        (
            # READS ZERO FOR A REASON THAT IS ITSELF A DEFECT.
            #
            # `attempt_no` is written from a payload key nothing ever sets, so
            # every recorded call claims to be attempt 1 and a retry is
            # invisible in the ledger. The zero below is the instrument, not
            # the system: retries did happen. Fixing the attempt column is a
            # prerequisite for this row meaning anything.
            "retried calls (ledger says)",
            f"{mean('before', 'retries'):.2f} — the attempt column is broken",
            "unproven",
            "INSTRUMENT DEFECT",
        ),
        (
            "failed calls",
            f"{mean('before', 'failed_calls'):.2f}",
            "unproven",
            "MEASURED / UNPROVEN",
        ),
        (
            "summed call time (s)",
            f"{sum(before_latency) / n:,.0f}",
            f"{sum(after_latency) / n:,.0f}",
            "DERIVED",
        ),
        (
            "p50 job time (s)",
            f"{percentile(before_latency, 0.50):,.0f}",
            f"{percentile(after_latency, 0.50):,.0f}",
            "DERIVED",
        ),
        (
            "p95 job time (s)",
            f"{percentile(before_latency, 0.95):,.0f}",
            f"{percentile(after_latency, 0.95):,.0f}",
            "DERIVED",
        ),
        (
            "p99 job time (s)",
            f"{percentile(before_latency, 0.99):,.0f}",
            f"{percentile(after_latency, 0.99):,.0f}",
            "DERIVED",
        ),
        (
            "cost per generation (USD)",
            f"{mean('before', 'usd'):.3f}",
            f"{mean('after', 'usd'):.3f}",
            "MEASURED",
        ),
        (
            "cost per plan a doctor could read (USD)",
            f"{sum(r['before']['usd'] for r in rows) / len(accepted):.3f}",
            f"{sum(r['after']['usd'] for r in rows) / len(accepted):.3f}",
            "DERIVED",
        ),
        (
            "jobs that produced a plan",
            f"{len(accepted)} of {len(rows)}",
            "unproven",
            "MEASURED / UNPROVEN",
        ),
        ("evidence retrieval calls", "not in the ledger", "not in the ledger", "UNPROVEN"),
        ("clinical pass rate", "unproven", "unproven", "UNPROVEN"),
        ("evidence pass rate", "unproven", "unproven", "UNPROVEN"),
        ("HOLD / BLOCK accuracy", "unproven", "unproven", "UNPROVEN"),
        ("four-language equivalence", "unproven", "unproven", "UNPROVEN"),
    ]

    widths = [max(len(str(row[i])) for row in lines) for i in range(4)]
    out: list[str] = []
    if as_markdown:
        out.append("| " + " | ".join(lines[0]) + " |")
        out.append("|" + "|".join("---" for _ in range(4)) + "|")
        for row in lines[1:]:
            out.append("| " + " | ".join(str(cell) for cell in row) + " |")
    else:
        for index, row in enumerate(lines):
            out.append("  ".join(str(cell).ljust(widths[i]) for i, cell in enumerate(row)))
            if index == 0:
                out.append("  ".join("-" * width for width in widths))

    out.append("")
    out.append("THE COST ROWS ARE CEILINGS, IN BOTH COLUMNS.")
    out.append("  Where a model has no published cached-input rate, the pricing table bills")
    out.append("  cached tokens at the FULL input rate rather than assuming a discount, because")
    out.append("  assuming one invents a vendor price. Nearly half the input on these jobs was")
    out.append("  cached, so the true figures are lower than both columns by the same kind of")
    out.append("  margin, and the RATIO between them is the sound part of this table.")
    out.append("")
    out.append("WHAT THE UNPROVEN ROWS NEED:")
    out.append(
        "  clinical and evidence pass rate, HOLD/BLOCK accuracy and four-language"
    )
    out.append(
        "  equivalence are judgements about CONTENT. The fixtures hold the real model"
    )
    out.append(
        "  output, so replaying the candidate against them can settle the first three;"
    )
    out.append(
        "  the fourth needs the same case delivered in two languages, which no recorded"
    )
    out.append("  job contains. Retries, failures and reasoning tokens on the AFTER side")
    out.append("  need a live run of the candidate, which has not happened.")
    out.append("")
    out.append("WHERE THE MONEY WENT, per stage, summed over these jobs:")
    for stage, totals in sorted(
        analysis["stage_totals"].items(), key=lambda item: -item[1]["usd"]
    ):
        mark = KEPT_AS.get(stage, "removed")
        out.append(
            f"  {stage:<30} {int(totals['calls']):>3} calls  "
            f"USD {totals['usd']:>7.3f}  {totals['latency_ms'] / 1000:>7.0f}s   {mark}"
        )
    return "\n".join(out)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("directory")
    parser.add_argument("--batch", type=int, default=16)
    parser.add_argument("--md", action="store_true")
    args = parser.parse_args(argv[1:])

    jobs = load(args.directory)
    if not jobs:
        print(f"no fixtures in {args.directory}")
        return 2
    print(f"{len(jobs)} recorded generations, verification batch {args.batch}\n")
    print(render(analyse(jobs, args.batch), args.md))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
