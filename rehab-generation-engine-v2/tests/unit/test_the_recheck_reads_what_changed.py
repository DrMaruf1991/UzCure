"""Bounded repair requires independent rechecking inside logical verification.

The previous no-recheck assertions also fail on deployed bffa4299. These pin the
retained repair/recheck code's own rules (a changed statement can never approve
itself or reuse its old supported verdict). Under the three-call contract
(owner, 2026-10-09) that code is never reached: the gate withholds every
rejected claim first (last test; behaviour in test_repair_gate_does_not_hold_on_bookkeeping).
"""

import re
from tests.pipeline_source import pipeline_source

SOURCE = pipeline_source()
# HX E-14 removed the dead HOLD branch; every run reaching the repair PROCEEDS.
START = SOURCE.index("            if repaired:" + chr(10))
REPAIR = SOURCE[START : SOURCE.index("        else:\n            unsupported =", START)]
# The recheck itself is CandidatePipeline._recheck_repairs since OP-11; the repair branch calls it.
assert "await self._recheck_repairs(" in REPAIR
REPAIR += SOURCE[SOURCE.index("    async def _recheck_repairs(") : SOURCE.index("    async def _withhold_unverified(")]


def test_one_independent_scoped_recheck_follows_bounded_repair():
    assert REPAIR.count("await self._verify(") == 1
    assert "bounded_recheck=True" in REPAIR
    assert "statements=recheck_claims" in REPAIR
    assert "self._call(" not in REPAIR


def test_a_changed_claim_needs_one_latest_supported_verdict():
    assert "len(by_path.get(path, [])) == 1" in REPAIR
    assert 'by_path[path][0].get("verdict") == "SUPPORTED"' in REPAIR
    # Only CHANGED (repaired) paths can be withheld by the recheck; an
    # unchanged neighbour keeps its first verdict unless the repair contradicts
    # it (then the repaired side is withheld). `scope - accepted` withheld
    # verified, unchanged exercises and emptied phases on staging; behaviour is
    # pinned in test_recheck_keeps_unchanged_verified_neighbours.py.
    assert "rejected_after = scope - accepted" not in REPAIR
    assert "rejected_after = (repaired_in_scope - accepted) | conflicting_repairs" in REPAIR
    assert "outcome.withheld_paths.extend(sorted(rejected_after))" in REPAIR


def test_the_repair_gate_records_requested_verified_and_withheld_paths():
    assert '"gate": "recheck"' in REPAIR
    for key in (
        "requested_scope",
        "rechecked",
        "omitted",
        "repaired_verified",
        "withheld_after_repair",
    ):
        assert f'"{key}"' in REPAIR


def test_post_repair_validation_does_not_invent_a_clinical_disposition():
    assert not re.search(r"\boutcome\.disposition\s*=(?!=)", REPAIR)


def test_repair_and_recheck_are_outside_the_three_call_contract():
    """Was: repair and recheck share the third layer and the five-request cap.
    EXACTLY THREE PAID CALLS (owner, 2026-10-09): the cap is three, neither stage
    is one of the generation's calls (the recorder refuses both), the gate turns
    every repair off with the contract's reason before the repair code could run,
    and rows recorded before the contract are still read as logical call 3."""
    from app.features.plan_generation.application.dispatch_budget import (
        GENERATION_STAGES,
        MAX_PHYSICAL_CALLS_PER_JOB,
    )
    from app.features.plan_generation.application.generation_condition import (
        LOGICAL_CALL_3,
        STAGE_OWNER,
    )

    assert MAX_PHYSICAL_CALLS_PER_JOB == 3
    assert "repair_rejected_artifact_paths" not in GENERATION_STAGES
    assert "recheck_repaired_artifact_paths" not in GENERATION_STAGES
    assert STAGE_OWNER["repair_rejected_artifact_paths"] == LOGICAL_CALL_3
    assert STAGE_OWNER["recheck_repaired_artifact_paths"] == LOGICAL_CALL_3
    gate = SOURCE.index("Exactly three paid calls: rejected claims are withheld for the doctor, never repaired.")
    assert SOURCE.rfind("repair = False", 0, gate) > SOURCE.rfind("if repair:", 0, gate)
    assert gate < SOURCE.index("await self._repair(")
