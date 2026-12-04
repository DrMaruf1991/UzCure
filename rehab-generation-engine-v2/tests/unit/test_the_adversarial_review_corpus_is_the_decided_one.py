"""D-6: the final adversarial review has its decided reviewer and a complete, admissible corpus.

The row: "Final adversarial reviewer choice; corpus file missing". ledger/decisions.md row D-6 decides
both: the reviewer is Fable 5.1 and the corpus is tests/integration/golden_cases/complex_corpus_2026-08,
because the corpus file the owner named was never in the workspace. Nothing pinned that the decided
corpus is present, complete in the four product languages, or admissible as case histories, so it could
go missing again exactly as the named file did. This file pins it.

Measured (server word count, the case body without its "# CASE n - XX" title line): 621 to 840 words per
file - case1 791-836, case2 760-840, case3 621-646, case4 693-729. The decision row describes the set as
"800-900-word"; only case1.en (836) and case2.en (840) are above 800, the other fourteen are shorter.
Every file is inside the binding 20-900-word admission range.
"""

from __future__ import annotations

import re
from pathlib import Path

from app.features.plan_generation.domain.case_history_limits import (
    CASE_HISTORY_MAX_WORDS,
    CASE_HISTORY_MIN_WORDS,
    case_history_word_count,
    case_history_word_problem,
)

ROOT = Path(__file__).resolve().parents[2]
LANGUAGES = ("en", "ru", "uz", "uz-cyrl")


def _decision() -> str:
    text = (ROOT / "ledger" / "decisions.md").read_text(encoding="utf-8")
    rows = [line for line in text.splitlines() if line.startswith("| D-6 |")]
    assert len(rows) == 1, rows
    return rows[0]


def _body(path: Path) -> str:
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines and lines[0].startswith("# CASE"), path.name
    return "\n".join(lines[1:])


def test_the_decision_names_the_reviewer_and_a_corpus_that_exists():
    row = _decision()
    assert "Fable 5.1" in row
    match = re.search(r"(tests/integration/golden_cases/[A-Za-z0-9_.\-]+)", row)
    assert match, row
    corpus = ROOT / match.group(1)
    assert corpus.is_dir(), corpus


def test_the_corpus_is_four_cases_in_the_four_product_languages_and_each_is_admissible():
    corpus = ROOT / re.search(r"(tests/integration/golden_cases/[A-Za-z0-9_.\-]+)", _decision()).group(1)
    files = sorted(corpus.glob("case*.md"))
    expected = {f"case{n}.{language}.md" for n in range(1, 5) for language in LANGUAGES}
    assert {path.name for path in files} == expected
    counts = {}
    for path in files:
        body = _body(path)
        assert case_history_word_problem(body) is None, (path.name, case_history_word_count(body))
        counts[path.name] = case_history_word_count(body)
    assert all(CASE_HISTORY_MIN_WORDS <= c <= CASE_HISTORY_MAX_WORDS for c in counts.values())
    # The long end of the admissible range is exercised (the point of a complex corpus).
    assert max(counts.values()) >= 800, counts
