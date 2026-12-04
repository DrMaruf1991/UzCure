"""The baseline tool must turn App Insights rows into the spec §2.2 table.

Canned `az monitor app-insights query` output, so the arithmetic is proven
offline; the live run is an ops step (P0-T6), never a test.
"""

import argparse
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ops"))

from generation_baseline import kql, marker, pct, report, rows  # noqa: E402

_COLUMNS = ["operation_Id", "t0", "t1", "calls", "cost", "pubmed", "done", "held", "term",
            "fcode", "operation_Id1", "start", "cyr", "words", "wall_s"]


def _row(op, *, calls, cost, pubmed, wall_s, cyr, done=0, held=0, term=0, fcode=""):
    return [op, "2026-09-10T10:00:00Z", "2026-09-10T10:05:00Z", calls, cost, pubmed, done,
            held, term, fcode, op, "2026-09-10T10:00:00Z", cyr, 120, wall_s]


_AZ_OUTPUT = {
    "tables": [
        {
            "name": "PrimaryResult",
            "columns": [{"name": name, "type": "dynamic"} for name in _COLUMNS],
            "rows": [
                _row("a", calls=15, cost=0.65, pubmed=54, wall_s=393.0, cyr=0.92, done=1),
                _row("b", calls=9, cost=0.30, pubmed=20, wall_s=120.0, cyr=0.88, term=1,
                     fcode="LANGUAGE_MISMATCH"),
                _row("c", calls=13, cost=0.39, pubmed=13, wall_s=235.0, cyr=0.0, done=1),
                _row("d", calls=5, cost=0.10, pubmed=5, wall_s=100.0, cyr=0.0, held=1),
            ],
        }
    ]
}


def test_the_table_splits_jobs_by_input_script_and_states_each_metric():
    table = report(rows(_AZ_OUTPUT)).splitlines()

    assert table[2] == "| Plan produced | 2/4 (50 %) | 1/2 (50 %) | 1/2 (50 %) |"
    assert table[3] == "| Physical LLM calls, p50 / p90 / max | 9 / 15 / 15 | 9 / 15 / 15 | 5 / 13 / 13 |"
    assert table[4] == "| Wall clock, p50 / p90 / max | 120 / 393 / 393 s | 120 / 393 / 393 s | 100 / 235 / 235 s |"
    assert table[5] == "| Cost, p50 per job | $0.30 | $0.30 | $0.10 |"
    assert table[6] == "| PubMed searches per job | 23 | 37 | 9 |"
    assert table[-1] == "Failure mix: LANGUAGE_MISMATCH 1, held 1"


def test_percentiles_are_nearest_rank_like_kql():
    assert pct([5, 9, 13, 15], 50) == 9
    assert pct([5, 9, 13, 15], 90) == 15
    assert pct([7], 90) == 7


def test_the_job_start_marker_is_an_option_after_the_switch_over():
    assert "message startswith 'candidate_job_started'" in kql("candidate_job_started")
    assert "message startswith 'structured_case_built'" in kql("structured_case_built")


def test_a_marker_that_could_break_out_of_the_query_is_refused():
    with pytest.raises(argparse.ArgumentTypeError):
        marker("x' or 1==1 or message startswith '")
