"""The server's registry support row is SUPPORTED only when the registry stands
behind the prescribed dose.

LEDGER C1-6: registry_support_statements built the REGISTRY support row for
every registry-bound exercise with support_state SUPPORTED, even when its own
text read "prescribed dose outside the registry range"; the row is attached to
the exercise's leaf claim as support, so the verifier was shown a registry
endorsement of a dose the registry does not stand behind. The state now follows
the same rule that decides a registry draft (_dose_registry_supported), and the
text no longer reads "within the registry range" for a dose that is not.
Replay comparison (staging corpus, 21 jobs): no recorded registry exercise was
out of range; requests, plans and findings are unchanged.
"""

from __future__ import annotations

import dataclasses
import json

import pytest

from tests.bench import candidate_hooks, fixtures
from tests.unit.test_candidate_final_plan_contract import run


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    original = fixtures.bench_pool
    monkeypatch.setattr(fixtures, "bench_pool", lambda n: [
        # This fixture asserts complete registry support, so its other
        # prescribed dimensions must be recorded too (not treated as free).
        dataclasses.replace(r, default_frequency="alpha",
            dosage_ranges={"sets_min": 1, "sets_max": 2, "days_min": 1, "days_max": 1})
        for r in original(n)])


def _registry_support(sets):
    seen = {}

    def author(req, value):
        value = candidate_hooks.author(req, value)
        value["plan"]["phases"][0]["exercises"][0]["sets"] = sets
        return value

    def verify(req, value):
        if req.generation_stage == "verify_complete_artifact":
            for claim in json.loads(req.user_message)["claims"]:
                if claim["claim_path"] == "phases.0.exercises.0":
                    seen["row"] = next(s for s in claim["support"] if s["provenance"]["channel"] == "REGISTRY")
        return candidate_hooks.verify(req, value)

    run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author,
         "verify_complete_artifact": verify})
    return seen["row"]


def test_a_dose_outside_the_registry_range_is_not_a_supported_registry_row():
    row = _registry_support(9)
    assert "outside the registry range" in row["text"]
    assert row["support_state"] == "UNSUPPORTED"


def test_a_dose_inside_the_registry_range_stays_supported():
    row = _registry_support(2)
    assert "within the registry range" in row["text"]
    assert row["support_state"] == "SUPPORTED"
