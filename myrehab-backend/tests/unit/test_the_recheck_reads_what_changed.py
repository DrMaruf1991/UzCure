"""Bounded repair requires independent rechecking inside logical verification.

The previous no-recheck assertions also fail on deployed bffa4299. The approved
contract is exactly three logical layers and at most six durable physical calls;
a changed statement cannot approve itself or reuse its old supported verdict.
Actual provider-double cases live in test_focused_followup_repair_and_handoff.
"""

from pathlib import Path
import re

SOURCE = Path("app/features/plan_generation/application/candidate_pipeline.py").read_text(
    encoding="utf-8"
)
START = SOURCE.index('if repaired and outcome.disposition == "PROCEED":')
REPAIR = SOURCE[START : SOURCE.index("        else:\n            unsupported =", START)]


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


def test_repair_and_recheck_share_third_layer_and_the_existing_six_request_cap():
    from app.features.plan_generation.application.dispatch_budget import MAX_PHYSICAL_CALLS_PER_JOB
    from app.features.plan_generation.application.generation_condition import (
        LOGICAL_CALL_3,
        STAGE_OWNER,
    )

    assert MAX_PHYSICAL_CALLS_PER_JOB == 6
    assert STAGE_OWNER["repair_rejected_artifact_paths"] == LOGICAL_CALL_3
    assert STAGE_OWNER["recheck_repaired_artifact_paths"] == LOGICAL_CALL_3
    assert "if repair and physical_calls_available() < 2:" in SOURCE
    assert SOURCE.count("await self._repair(") == 1
