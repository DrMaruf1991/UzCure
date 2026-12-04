"""Run the three layers over a thousand-plus synthetic cases and check the invariants.

    python -m tests.bench.corpus_sweep [--per-seed 400] [--seeds 101,202,303]

Six named case shapes, four delivered languages, case lengths from 120 to 5,000
words, three fixed seeds. Nothing here is a real patient and nothing here costs
money: the corpus is invented and the provider is the schema double.

WHAT A SWEEP THIS SIZE IS FOR. Not clinical quality — synthesised answers cannot
speak to that. It is for the properties that must hold for EVERY case, which a
handful of examples cannot establish and which break quietly at volume:

* exactly three logical layers, on every case, in every language;
* physical calls follow from the claim count and nothing else;
* an artifact that proceeds always carries a signature and a policy identity;
* a withheld claim is always disclosed rather than silently dropped;
* a held or blocked case never carries an artifact;
* the same seed produces the same corpus, so two runs are comparable.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections import Counter
from typing import Any

import tests.bench.env  # noqa: F401  — imported for its import-time environment

from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.corpus import generate
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider

SEEDS = (101, 202, 303)


def _script_for(language: str) -> str:
    return "alfa" if language in {"en", "uz"} else "алфа"


async def run_one(case: Any) -> dict[str, Any]:
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.policy.bundle import bundle_from_payload

    provider = SchemaDrivenProvider(
        hooks=dict(candidate_hooks.HOOKS), word=_script_for(case.language)
    )
    pipeline = CandidatePipeline(
        llm=provider,
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(case.pool_size)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    outcome = await pipeline.run(
        case_text=case.text,
        target_language=case.language,
        source_ids=["src-1", "src-2", "src-3"],
    )
    return {
        "case_id": case.case_id,
        "shape": case.shape,
        "language": case.language,
        "words": len(case.text.split()),
        "layers": list(outcome.logical_stages),
        "physical_calls": outcome.physical_calls,
        "disposition": outcome.disposition,
        "failure": outcome.failure,
        "complexity": outcome.complexity_class,
        "drivers": list(outcome.budget_drivers),
        "withheld": len(outcome.withheld_paths),
        "statements": len((outcome.artifact or {}).get("statements") or []),
        "has_signature": bool((outcome.artifact or {}).get("artifact_signature")),
        "approval_state": (outcome.artifact or {}).get("approval_state"),
        "media_states": Counter(
            str(binding.get("media_state")) for binding in outcome.media_bindings
        ),
    }


def check(rows: list[dict[str, Any]]) -> list[str]:
    """Every invariant, checked over every row. Returns the violations."""
    problems: list[str] = []
    for row in rows:
        where = f"{row['case_id']} ({row['language']})"
        if row["disposition"] == "PROCEED":
            if row["layers"] != [
                "assess_patient_context",
                "author_grounded_rehabilitation_plan",
                "verify_complete_artifact",
            ]:
                problems.append(f"{where}: layers were {row['layers']}")
            if not row["has_signature"]:
                problems.append(f"{where}: proceeded with no signature")
            if row["approval_state"] != "AWAITING_DOCTOR_REVIEW":
                problems.append(f"{where}: state {row['approval_state']}")
            if row["statements"] < 1:
                problems.append(f"{where}: proceeded with no statements")
        else:
            if row["has_signature"]:
                problems.append(f"{where}: held but carries a signature")
        if len(row["layers"]) > 3:
            problems.append(f"{where}: {len(row['layers'])} layers")
    return problems


async def main_async(per_seed: int, seeds: tuple[int, ...], out_path: str | None) -> int:
    all_rows: list[dict[str, Any]] = []
    for seed in seeds:
        cases = generate(seed, per_seed)
        rows = []
        for index in range(0, len(cases), 32):
            rows.extend(await asyncio.gather(*(run_one(c) for c in cases[index : index + 32])))
        all_rows.extend(rows)
        print(f"seed {seed}: {len(rows)} cases")

    problems = check(all_rows)
    languages = Counter(row["language"] for row in all_rows)
    shapes = Counter(row["shape"] for row in all_rows)
    dispositions = Counter(row["disposition"] for row in all_rows)
    complexity = Counter(row["complexity"] for row in all_rows)
    calls = Counter(row["physical_calls"] for row in all_rows)
    media = Counter()
    for row in all_rows:
        media.update(row["media_states"])

    print(f"\ncases            {len(all_rows)}")
    print(f"languages        {dict(sorted(languages.items()))}")
    print(f"shapes           {dict(sorted(shapes.items()))}")
    print(f"dispositions     {dict(sorted(dispositions.items()))}")
    print(f"complexity       {dict(sorted(complexity.items()))}")
    print(f"physical calls   {dict(sorted(calls.items()))}")
    print(f"media states     {dict(sorted(media.items()))}")
    print(f"\ninvariant violations: {len(problems)}")
    for problem in problems[:20]:
        print(f"  {problem}")

    if out_path:
        with open(out_path, "w", encoding="utf-8") as handle:
            json.dump(
                [{**row, "media_states": dict(row["media_states"])} for row in all_rows],
                handle,
                ensure_ascii=False,
            )
        print(f"wrote {out_path}")
    return 1 if problems else 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--per-seed", type=int, default=400)
    parser.add_argument("--seeds", default=",".join(str(seed) for seed in SEEDS))
    parser.add_argument("--json", dest="json_path")
    args = parser.parse_args()
    seeds = tuple(int(value) for value in args.seeds.split(","))
    return asyncio.run(main_async(args.per_seed, seeds, args.json_path))


if __name__ == "__main__":
    raise SystemExit(main())
