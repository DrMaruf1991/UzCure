"""Snapshot of every top-level key a doctor's job `result` can carry.

The web review screen classifies each top-level key (rendered / not for
display / retired). Its guard reads this snapshot, committed in the web repo at
apps/web/contracts/served-result-keys.json, so it never depends on a sibling
engine checkout (evidence_gaps drifted out unseen that way, 2026-10-10).

Sources, read from code, never transcribed:
  - GeneratedPlan's fields (to_api_dict is model_dump of them);
  - the literal keys and `result["k"] =` assignments in
    jobs/worker._outcome_to_result;
  - the read projection's top-level keys (approval_use_case.READ_PROJECTION_KEYS)
    and a held result's spread provenance (api/routes._HELD_PROVENANCE).

Regenerate (engine root, pinned environment):
    python scripts/build_served_result_keys.py > snapshots/served-result-keys.json
    cp snapshots/served-result-keys.json <web>/apps/web/contracts/served-result-keys.json
Checked by tests/features/plan_generation/contract/test_served_result_keys.py.
"""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _worker_keys() -> set[str]:
    tree = ast.parse((ROOT / "app/features/plan_generation/jobs/worker.py").read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_outcome_to_result")
    keys: set[str] = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "result" for t in node.targets):
            if isinstance(node.value, ast.Dict):
                keys |= {k.value for k in node.value.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)}
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if (isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name) and t.value.id == "result"
                        and isinstance(t.slice, ast.Constant) and isinstance(t.slice.value, str)):
                    keys.add(t.slice.value)
    return keys


def _module_tuple(relative: str, name: str) -> tuple[str, ...]:
    """A module-level tuple of strings, read without importing the module
    (the route modules need deployment settings to import)."""
    tree = ast.parse((ROOT / relative).read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return tuple(ast.literal_eval(node.value))
    raise LookupError(f"{relative}: {name} not found")


def build() -> dict[str, list[str]]:
    from app.features.plan_generation.domain.entities import GeneratedPlan

    _HELD_PROVENANCE = _module_tuple("app/features/plan_generation/api/routes.py", "_HELD_PROVENANCE")
    READ_PROJECTION_KEYS = _module_tuple(
        "app/features/plan_generation/application/approval_use_case.py", "READ_PROJECTION_KEYS")

    plan = set(GeneratedPlan.model_fields)
    return {
        "generated_plan": sorted(plan),
        "job_result": sorted(_worker_keys() - plan),
        "read_projection": sorted(READ_PROJECTION_KEYS),
        "held_provenance": sorted(_HELD_PROVENANCE),
    }


def render() -> str:
    return json.dumps(build(), indent=2) + "\n"


if __name__ == "__main__":
    sys.stdout.write(render())
