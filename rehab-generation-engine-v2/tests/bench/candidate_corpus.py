"""The three-call pipeline over the real four-language corpus, offline.

`corpus.py` feeds English text in every language, so it measures the output
language only. These are the 16 committed complex cases: 4 cases x en, ru,
uz, uz-cyrl, 630-850 words each, the Cyrillic ones fully Cyrillic. They are
driven through `CandidatePipeline` with the schema double and the bench
evidence and registry. Nothing reaches a vendor or PubMed. It measures the
input side (calls per stage, prompt size), never clinical quality.

The baseline holds counts and sizes only; the corpus is synthetic and already
in the repository, so no recording and no PHI enters it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tests.bench import candidate_hooks
from tests.bench.candidate import run_case

CORPUS_DIR = (
    Path(__file__).resolve().parents[1] / "integration" / "golden_cases" / "complex_corpus_2026-08"
)
BASELINE = Path(__file__).resolve().parent / "baselines" / "candidate_corpus.json"
# About 48 authored statements plus the server's leaf questions: well under one
# verification call's capacity (MAX_VERIFY_BATCH). A fixture parameter, not a
# measurement; the live benchmark (P4-T7) measures real claim counts.
STATEMENTS = 48
# Growth in prompt characters above this fraction fails; a shrink never does.
PROMPT_GROWTH_TOLERANCE = 0.05


def corpus_cases() -> list[tuple[str, str, str]]:
    """(case_id, language, text) for the 16 files, in a stable order."""
    cases = []
    for path in sorted(CORPUS_DIR.glob("case*.md")):
        case_id = path.name[: -len(".md")]
        cases.append((case_id, case_id.split(".", 1)[1], path.read_text(encoding="utf-8")))
    return cases


async def measure() -> list[dict[str, Any]]:
    saved = candidate_hooks.AUTHORED_STATEMENT_COUNT
    rows: list[dict[str, Any]] = []
    try:
        for case_id, language, text in corpus_cases():
            run = await run_case(
                case_id=case_id,
                case_text=text,
                language=language,
                statement_count=STATEMENTS,
                # Legacy compatibility: the committed baselines measure main's content.
                label_lines="withhold",
            )
            stages = [call["stage"] for call in run.calls]
            rows.append(
                {
                    "case_id": run.case_id,
                    "language": run.language,
                    "case_words": run.case_words,
                    "disposition": run.disposition,
                    "failure": run.failure,
                    "physical_calls": run.physical_calls,
                    "calls_by_stage": {
                        stage: stages.count(stage) for stage in dict.fromkeys(stages)
                    },
                    # A-CALL-4: one search per distinct query; a moved search is drift.
                    "evidence_retrievals": run.evidence_retrievals,
                    "input_chars": run.input_chars,
                }
            )
    finally:
        # run_case sets the module-level statement count; never leak it into
        # the tests that run after this one.
        candidate_hooks.AUTHORED_STATEMENT_COUNT = saved
    return rows


def drift(rows: list[dict[str, Any]], baseline: list[dict[str, Any]]) -> list[str]:
    """What changed against the committed baseline; empty means no drift."""
    expected = {row["case_id"]: row for row in baseline}
    seen = {row["case_id"] for row in rows}
    problems: list[str] = []
    if set(expected) != seen:
        problems.append(f"case set changed: {sorted(set(expected) ^ seen)}")
    for row in rows:
        base = expected.get(row["case_id"])
        if base is None:
            continue
        for key in ("disposition", "physical_calls", "calls_by_stage", "evidence_retrievals"):
            if row[key] != base[key]:
                problems.append(f"{row['case_id']}: {key} {base[key]!r} -> {row[key]!r}")
        if row["input_chars"] > base["input_chars"] * (1 + PROMPT_GROWTH_TOLERANCE):
            problems.append(
                f"{row['case_id']}: input_chars {base['input_chars']} -> {row['input_chars']}"
            )
    return problems
