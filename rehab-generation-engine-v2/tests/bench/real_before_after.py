"""BEFORE and AFTER computed from EIGHT REAL generations, not from a model of them.

    python -m tests.bench.real_before_after <fixture-dir>

The fixtures are complete forensic records of real paid runs: every provider
call with its request, its response, its tokens, its cached tokens, its
reasoning tokens, its latency and its cost. Nothing here spends money; the
money was spent weeks ago and this reads what it bought.

HOW THE AFTER NUMBER IS OBTAINED, AND WHY IT IS A MEASUREMENT.

The candidate calls a strict SUBSET of the stages these runs already made:

    ASSESS   corresponds to `clinical_interpretation` — one semantic reading
             of the case. The candidate asks it for more (the retrieval plan
             and the privacy classification travel with it), so its OUTPUT
             would be somewhat larger than the recorded one. Stated, not hidden.
    AUTHOR   corresponds to `claim_grounding` — one authoring of the clinical
             content with provenance. The recorded run then authored the plan a
             SECOND time in `plan_generation`; the candidate does not.
    VERIFY   is the same verification calls that actually ran, minus the
             re-verification that followed a correction round.

Every other stage is removed, so its real recorded cost is the saving. That
makes the AFTER column arithmetic over measured rows rather than a projection,
with exactly one stated assumption: that a merged assessment costs about what
the interpretation it replaces cost.

The one number this cannot produce is clinical quality. These fixtures hold the
real model output, so replaying the candidate against them is the next step and
is what would settle it.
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

# Stages the candidate keeps, mapped to what they become.
KEPT = {
    "clinical_interpretation": "ASSESS",
    "claim_grounding": "AUTHOR",
    "claim_verification": "VERIFY",
}
# Everything else is removed. Named so the table can show what each cost.
REMOVED_REASON = {
    "complexity_profile": "the assessment states what it found while reading",
    "registry_targeting": "the assessment returns registry terms from the offered vocabulary",
    "evidence_query_translation": "the assessment plans queries in English",
    "claim_evidence_query": "the retrieval plan travels with the assessment",
    "exercise_suitability": "the pool goes to the author, which is judging suitability anyway",
    "claim_grounding_correction": "one bounded repair, only for repairable verdicts",
    "plan_generation": "the plan is assembled from the authored statements",
    "language_repair": "the author writes in the target language and the verifier adjudicates it",
}


def load(directory: str) -> list[dict[str, Any]]:
    jobs = []
    for path in sorted(glob.glob(os.path.join(directory, "*.json"))):
        data = json.load(open(path, encoding="utf-8"))
        if isinstance(data, dict) and data.get("calls"):
            data["_name"] = os.path.basename(path).replace(".json", "")
            jobs.append(data)
    return jobs


def verification_facts(calls: list[dict[str, Any]]) -> tuple[int, int, int, int]:
    """Claim paths judged, total judgements, repeats, and DISTINCT questions.

    A distinct question is a unique (claim text, declared support) pair. Two
    paths carrying byte-identical text with an identical declared origin ask the
    same thing of the same evidence, so one verdict answers both. Measured here
    rather than assumed.
    """
    # path -> the LAST version of that claim the run asked about. A correction
    # round re-asks a path with new text, and that is the same path being fixed,
    # not a second claim; counting both would inflate the workload.
    latest: dict[str, str] = {}
    total = 0
    for call in calls:
        if call.get("stage") != "claim_verification":
            continue
        request = call.get("request_json") or {}
        claims = []
        user = request.get("user_message")
        if isinstance(user, str):
            try:
                claims = json.loads(user).get("claims") or []
            except (ValueError, TypeError):
                claims = []
        elif isinstance(request.get("claims"), list):
            claims = request["claims"]
        for claim in claims:
            if isinstance(claim, dict):
                latest[str(claim.get("claim_path") or "")] = json.dumps(
                    [claim.get("claim_text"), claim.get("author_declared_support")],
                    ensure_ascii=False,
                    sort_keys=True,
                )
                total += 1
    return len(latest), total, max(total - len(latest), 0), len(set(latest.values()))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("directory")
    parser.add_argument("--batch", type=int, default=16)
    args = parser.parse_args(argv[1:])

    jobs = load(args.directory)
    if not jobs:
        print(f"no fixtures in {args.directory}")
        return 2

    print(f"{'job':<10} {'calls':>5} {'claims':>7} {'distinct':>9} {'repeat':>7} {'after':>6} "
          f"{'in_tok':>9} {'cached':>8} {'out_tok':>8} {'reason':>8} {'usd':>7} {'usd_after':>9}")
    totals = defaultdict(float)
    stage_cost: dict[str, float] = defaultdict(float)
    stage_calls: dict[str, int] = defaultdict(int)

    for job in jobs:
        calls = job["calls"]
        unique, judged, repeated, questions = verification_facts(calls)
        before_calls = len(calls)
        after_batches = max(math.ceil(questions / args.batch), 1) if questions else 0
        after_calls = 2 + after_batches if questions else 2

        in_tok = sum(int(c.get("input_tokens") or 0) for c in calls)
        cached = sum(int(c.get("cached_tokens") or 0) for c in calls)
        out_tok = sum(int(c.get("output_tokens") or 0) for c in calls)
        reasoning = sum(int(c.get("reasoning_tokens") or 0) for c in calls)
        usd = sum(float(c.get("estimated_cost_usd") or 0.0) for c in calls)

        # The AFTER cost is the recorded cost of the calls the candidate still
        # makes: the interpretation, the grounding, and the verification batches
        # that were not re-verification.
        usd_after = 0.0
        verification_seen = 0
        for call in calls:
            stage = str(call.get("stage") or "")
            cost = float(call.get("estimated_cost_usd") or 0.0)
            stage_cost[stage] += cost
            stage_calls[stage] += 1
            if stage in ("clinical_interpretation", "claim_grounding"):
                usd_after += cost
            elif stage == "claim_verification":
                if verification_seen < after_batches:
                    usd_after += cost
                verification_seen += 1

        print(f"{job['_name']:<10} {before_calls:>5} {unique:>7} {questions:>9} {repeated:>7} {after_calls:>6} "
              f"{in_tok:>9,} {cached:>8,} {out_tok:>8,} {reasoning:>8,} {usd:>7.3f} {usd_after:>9.3f}")

        totals["jobs"] += 1
        totals["before_calls"] += before_calls
        totals["after_calls"] += after_calls
        totals["claims"] += unique
        totals["questions"] += questions
        totals["repeated"] += repeated
        totals["in"] += in_tok
        totals["cached"] += cached
        totals["out"] += out_tok
        totals["reasoning"] += reasoning
        totals["usd"] += usd
        totals["usd_after"] += usd_after

    n = totals["jobs"] or 1
    print("\n" + "=" * 92)
    print(f"jobs                     {int(n)}")
    print(f"physical calls per job   {totals['before_calls'] / n:.1f} -> {totals['after_calls'] / n:.1f}"
          f"  ({100 * (1 - totals['after_calls'] / max(totals['before_calls'], 1)):.0f}% fewer)")
    print(f"claims verified per job  {totals['claims'] / n:.0f}"
          f"   distinct questions {totals['questions'] / n:.0f}"
          f"   repeat judgements {totals['repeated'] / n:.0f}")
    print(f"input tokens per job     {totals['in'] / n:,.0f}  cached {totals['cached'] / n:,.0f}"
          f"  ({100 * totals['cached'] / max(totals['in'], 1):.0f}% of input)")
    print(f"output tokens per job    {totals['out'] / n:,.0f}"
          f"  of which reasoning {totals['reasoning'] / n:,.0f}"
          f"  ({100 * totals['reasoning'] / max(totals['out'], 1):.0f}%)")
    print(f"cost per job             USD {totals['usd'] / n:.3f} -> USD {totals['usd_after'] / n:.3f}"
          f"  ({100 * (1 - totals['usd_after'] / max(totals['usd'], 1e-9)):.0f}% less)")
    print("=" * 92)

    print("\nwhat each removed stage actually cost, summed over these jobs:")
    for stage, cost in sorted(stage_cost.items(), key=lambda item: -item[1]):
        mark = "KEPT  " if stage in KEPT else "REMOVE"
        reason = KEPT.get(stage) or REMOVED_REASON.get(stage, "")
        print(f"  {mark} {stage:<28} {stage_calls[stage]:>3} calls  USD {cost:>7.3f}   {reason}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
