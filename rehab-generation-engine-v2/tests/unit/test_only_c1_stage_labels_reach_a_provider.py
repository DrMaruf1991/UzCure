"""C1: clinical stage labels remain three, with bounded downstream presentation operations.

`generation_condition.STAGE_OWNER` held fifteen labels and folded the
incumbent's fourteen into three buckets after the fact, so every incumbent job
logged `generation_contract_violated` and nothing failed the build (pipeline
review §1.3). Repair and independent recheck belong to verification, never a fourth stage.
"""

from __future__ import annotations

import ast
from pathlib import Path

from app.features.plan_generation.application.generation_condition import (
    LOGICAL_CALL_1,
    LOGICAL_CALL_2,
    LOGICAL_CALL_3,
    STAGE_OWNER,
)

REPO = Path(__file__).resolve().parents[2]
C1 = {
    "assess_patient_context",
    "author_grounded_rehabilitation_plan",
    "verify_complete_artifact",
    "repair_rejected_artifact_paths",
    "recheck_repaired_artifact_paths",
}


def _strings(node: ast.AST):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node.value
    elif isinstance(node, ast.IfExp):
        yield from _strings(node.body)
        yield from _strings(node.orelse)


def stage_literals_outside_c1(root: Path, allowed: set[str]) -> list[str]:
    """Every `generation_stage=<literal>` under `root/app` that is not a C1 label."""
    found: list[str] = []
    for path in sorted((root / "app").rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if rel in allowed:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.keyword) and node.arg == "generation_stage":
                found.extend(f"{rel}: {value}" for value in _strings(node.value) if value not in C1)
    return found


def test_stage_owner_is_exactly_three_logical_stages_including_bounded_recheck():
    assert STAGE_OWNER == {
        "assess_patient_context": LOGICAL_CALL_1,
        "author_grounded_rehabilitation_plan": LOGICAL_CALL_2,
        "author_complete_plan_single_request": LOGICAL_CALL_2,
        # SPEC-ORCHESTRATOR: logical call 2's one gap continuation (cap 6 only then).
        "author_gap_continuation": LOGICAL_CALL_2,
        "verify_complete_artifact": LOGICAL_CALL_3,
        "repair_rejected_artifact_paths": LOGICAL_CALL_3,
        "recheck_repaired_artifact_paths": LOGICAL_CALL_3,
        # Projection operations are separately budgeted, downstream of the
        # verified clinical master. They do not create clinical stages 4/5.
        "translate_plan_presentations": LOGICAL_CALL_3,
        "verify_plan_presentations": LOGICAL_CALL_3,
    }
    assert set(STAGE_OWNER.values()) == {LOGICAL_CALL_1, LOGICAL_CALL_2, LOGICAL_CALL_3}


def test_no_other_generation_stage_literal_exists_under_app():
    assert stage_literals_outside_c1(REPO, set()) == []


def test_the_gate_fails_on_an_extra_literal(tmp_path):
    module = tmp_path / "app" / "features" / "x.py"
    module.parent.mkdir(parents=True)
    module.write_text(
        "request = LLMRequest(generation_stage='complexity_profile')\n"
        "other = LLMRequest(generation_stage='a' if flag else 'verify_complete_artifact')\n",
        encoding="utf-8",
    )
    assert stage_literals_outside_c1(tmp_path, set()) == [
        "app/features/x.py: complexity_profile",
        "app/features/x.py: a",
    ]
