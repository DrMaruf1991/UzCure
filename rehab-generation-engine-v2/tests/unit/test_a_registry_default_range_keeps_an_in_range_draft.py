"""A registry default written as a range supports a dose inside it.

LEDGER C1-7. `_dose_registry_supported` compared a prescribed dose with the
row's default by taking the FIRST number of each: a default stored as the
range "8-12" read as 8, so 10 repetitions were "not the registry's", the
refused exercise was not draftable, and the registry exercise was removed
instead of being delivered to the doctor as a draft (registry_binding.py,
the default comparison).

The default is now read as the registry wrote it: one number is a value the
dose must equal, two numbers are a range the dose must fall inside. Parsing
registry data, not a clinical rule.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.features.plan_generation.application.pipeline.registry_binding import _dose_registry_supported
from tests.bench import candidate_hooks, fixtures
from tests.bench.fixtures import bench_pool
from tests.unit.test_a_refused_registry_exercise_is_a_doctor_draft_not_a_lost_plan import (
    EXERCISES,
    _echo_replace,
    _refuse_exercises,
    _three_registry_exercises,
)
from tests.unit.test_candidate_final_plan_contract import run


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def test_the_rule_reads_a_range_default_as_a_range():
    row = replace(bench_pool(1)[0], default_reps="8-12", dosage_ranges=None)
    assert _dose_registry_supported({"reps": 10}, row)
    assert _dose_registry_supported({"reps": 12}, row)
    assert not _dose_registry_supported({"reps": 20}, row)
    assert _dose_registry_supported({"reps": 10}, replace(row, default_reps="10"))
    assert not _dose_registry_supported({"reps": 11}, replace(row, default_reps="10"))


def test_a_refused_in_range_exercise_is_a_draft_not_removed(monkeypatch):
    """THE REPRODUCTION through the pipeline: three registry exercises refused
    for advisory prose, prescribed 10 reps against a default of "8-12"."""
    ranged = lambda size: [replace(row, default_reps="8-12") for row in bench_pool(size)]  # noqa: E731
    monkeypatch.setattr(fixtures, "bench_pool", ranged)
    outcome, _ = run({**candidate_hooks.HOOKS,
                      "author_grounded_rehabilitation_plan": _three_registry_exercises,
                      "verify_complete_artifact": _refuse_exercises(),
                      "repair_rejected_artifact_paths": _echo_replace})
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    assert set(outcome.artifact.get("exercise_drafts") or {}) == set(EXERCISES)
    assert len(outcome.artifact["plan"]["phases"][0]["exercises"]) == 3
