"""A path the repair cannot be asked about does not cancel the paths it can.

REPRODUCED FROM A REAL DOCTOR'S RUN. Production job 28bcc48c (Uzbek Latin,
build 059e3007, 2026-09-07) recorded:

    gate repair  decision=skipped
      reason:     1 rejected path(s) match no plan leaf or statement:
                  ['reassessment']
      repairable: ['reassessment', 'phases.1.exercises.0',
                   'plan_metadata.start_date']

Three paths were repairable. One of them named nothing the repair could act on,
and that cancelled the other two. `phases.1.exercises.0` and
`plan_metadata.start_date` were never repaired and were withheld, so the doctor
lost an exercise from phase two and the plan's start date.

THIS IS A RECURRENCE. `cae6fe8` fixed exactly this shape for UNREPAIRABLE
claims — "an unrepairable claim is withheld; it does not cancel the repair of
the others" — and the branch a few lines below it, for a selector matching no
leaf, kept the old behaviour. Fixing one branch of a class is not fixing the
class, which is why the last test here guards the class instead of the branch.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

SOURCE = (Path(__file__).resolve().parents[2] /
    "app/features/plan_generation/application/candidate_pipeline.py").read_text(encoding="utf-8")


def _gate_region() -> str:
    start = SOURCE.index("        unknown_selectors = [")
    return SOURCE[start : start + 2200]


def test_the_unfit_path_is_dropped_rather_than_the_repair():
    assert "repairable = [" in _gate_region(), "the unfit paths must leave `repairable`"


def test_the_repair_still_runs_when_something_remains_repairable():
    cancel = re.search(
        r"if repair and unknown_selectors:\s*\n\s*repair = False", _gate_region()
    )
    assert cancel is None, "one unfit selector must not set repair = False for all of them"


def test_the_unfit_path_is_withheld_and_the_doctor_is_told():
    region = _gate_region()
    assert "withheld_paths.extend" in region
    assert "withheld_reasons" in region


def test_the_repair_is_still_refused_when_nothing_is_left_to_repair():
    assert "if not repairable" in _gate_region(), "an empty set must still skip the call"


def test_only_policy_or_empty_scope_or_insufficient_budget_can_cancel_the_repair():
    """THE CLASS, not the branch.

    Every `repair = False` in this gate must sit directly under an empty-scope
    or insufficient repair-plus-recheck budget guard. `cae6fe8` fixed one branch of this shape
    and the next branch kept the defect; a barrier on the class is what stops
    the third one.
    """
    start = SOURCE.index("        repair, why, repairable = needs_repair(verdicts)")
    end = SOURCE.index("        if repair:", start)
    lines = SOURCE[start:end].split("\n")
    cancels = 0
    for index, line in enumerate(lines):
        if line.strip() != "repair = False":
            continue
        cancels += 1
        guard = ""
        for back in range(index - 1, -1, -1):
            candidate = lines[back].strip()
            if candidate and not candidate.startswith("#"):
                guard = candidate
                break
        # The third guard is the same budget in seconds: what remains of the
        # one generation deadline cannot fund a repair AND its recheck.
        assert guard in {
            "if repair and self._execution.repair_operations == 0:",
            "if not repairable:",
            "if repair and physical_calls_available() < 2:",
            "if repair and remaining_s is not None and remaining_s < 2 * MIN_PROVIDER_CALL_SECONDS:",
        }, (
            "repair cancellation needs policy prohibition, empty scope or insufficient budget; "
            f"unexpected guard: {guard!r}"
        )
    assert cancels, "the gate must still be able to refuse a repair that cannot help"


@pytest.mark.parametrize("remaining", [1, 2])
def test_unknown_selector_never_cancels_valid_repair_but_recheck_budget_is_required(monkeypatch, remaining):
    from app.features.plan_generation.application import candidate_pipeline as cp
    from app.features.plan_generation.application.candidate_delivery import may_deliver
    from tests.bench import candidate_hooks
    from tests.bench.schema_double import SchemaDrivenProvider
    from tests.unit.test_repair_gate_does_not_hold_on_bookkeeping import _run, _echo_replace

    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    monkeypatch.setattr(cp, "physical_calls_available", lambda: remaining)
    rounds = []

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        rounds.append(req)
        if len(rounds) == 1:
            row = next(row for row in value["verdicts"] if row["claim_path"] == "safety_alerts")
            row.update(verdict="UNSUPPORTED", repairable=True,
                       repair_instruction="Reconcile the stop criterion with the supplied facts.")
            value["verdicts"].append({**row, "claim_path": "missing_selector"})
        return value

    provider = SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS,
        "verify_complete_artifact": verify, "repair_rejected_artifact_paths": _echo_replace})
    outcome = _run(provider)
    assert "missing_selector" in outcome.withheld_paths
    assert outcome.withheld_reasons["missing_selector"] == "repair:NO_SUCH_LEAF"
    assert len(outcome.logical_stages) == 3
    repairs = [call for call in provider.calls if call.stage == "repair_rejected_artifact_paths"]
    if remaining == 2:
        assert len(repairs) == 1 and len(rounds) == 2
        assert "safety_alerts" in outcome.repaired_paths
        assert "safety_alerts" not in outcome.withheld_paths
    else:
        assert repairs == [] and len(rounds) == 1
        assert "safety_alerts" in outcome.withheld_paths
        assert not outcome.artifact["plan"]["safety_alerts"]
        assert not may_deliver(outcome.artifact, None).permitted
