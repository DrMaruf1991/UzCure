"""§8.3: one plan schema generated from the domain entity, one language-ratio
table, one per-call deadline cap and one call view. The frozen hand-written
schema is the reference: every property, type, enum, bound, pattern, required
list and description the model reads must come out of GeneratedPlan equal."""
from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
FROZEN = REPO / "tests/fixtures/delivered_plan_schema_frozen.json"
PG = REPO / "app/features/plan_generation"
KEYS = (
    "type", "enum", "minimum", "maximum", "minLength", "maxLength",
    "minItems", "maxItems", "pattern", "description", "additionalProperties",
)


def schema_diff(wire, generated, path="plan"):
    wire, generated = wire or {}, generated or {}
    problems = [
        f"{path}: {key} wire={wire.get(key)!r} gen={generated.get(key)!r}"
        for key in KEYS
        if wire.get(key) != generated.get(key)
    ]
    wire_props, gen_props = wire.get("properties") or {}, generated.get("properties") or {}
    for name in sorted(set(wire_props) | set(gen_props)):
        if name not in gen_props:
            problems.append(f"{path}.{name}: only in wire")
        elif name not in wire_props:
            problems.append(f"{path}.{name}: only in generated")
        else:
            problems.extend(schema_diff(wire_props[name], gen_props[name], f"{path}.{name}"))
    if "items" in wire or "items" in generated:
        problems.extend(schema_diff(wire.get("items"), generated.get("items"), f"{path}[]"))
    if sorted(wire.get("required") or []) != sorted(generated.get("required") or []):
        problems.append(
            f"{path}: required wire={sorted(wire.get('required') or [])} "
            f"gen={sorted(generated.get('required') or [])}"
        )
    for union in ("anyOf", "oneOf"):
        if (union in wire) != (union in generated):
            problems.append(f"{path}: {union} present on one side only")
    return problems


def test_the_plan_schema_is_generated_from_the_entity_and_equals_the_frozen_one():
    from app.features.plan_generation.application.llm_functions import delivered_plan_schema

    problems = schema_diff(json.loads(FROZEN.read_text(encoding="utf-8")), delivered_plan_schema())
    assert problems == [], "\n".join(problems)


def test_the_hand_written_schema_module_is_gone():
    assert importlib.util.find_spec("app.features.plan_generation.infrastructure.output_schema") is None


def test_the_parallel_plan_contract_in_app_schemas_is_gone():
    """A second, complete plan contract that nothing imported.

    app/schemas/plan_generation.py held 16 Pydantic classes and 234 lines covering
    request and response -- not a re-export, since none of its class names appeared
    anywhere else in the repository. The live contract is
    app/features/plan_generation/api/schemas.py, a different DTO shape.

    It was worse than dead weight. Its GeneratedExercise carried name_ru / name_uz /
    display_name_ru / display_name_uz: a THREE-language shape for a four-language
    product, sitting in the obvious place a newcomer would look for the plan schema.
    The danger of a parallel contract is not that it runs; it is that someone
    believes it.

    This assertion belongs in this file because this file's premise is that there is
    one plan schema.
    """
    assert importlib.util.find_spec("app.schemas.plan_generation") is None


def test_one_language_ratio_table():
    # RATIO/WEIGHT as a whole name segment: _GENERATION_DEADLINE_BY_JOB is not a ratio table.
    pattern = re.compile(r"^\s*_?(?:[A-Z]+_)*(?:RATIO|WEIGHT)(?:_[A-Z]+)*\s*:\s*dict\[str,\s*float\]", re.M)
    owners = sorted(
        path.relative_to(REPO).as_posix() for path in PG.rglob("*.py") if pattern.search(path.read_text(encoding="utf-8"))
    )
    assert owners == ["app/features/plan_generation/application/candidate_budget.py"]


def test_one_per_call_deadline_cap():
    # Decision D-1: the per-call ceiling is the attempt deadline itself; there
    # is no second constant (MAX_CALL_DEADLINE_S was one), and the attempt
    # deadline is defined in one place.
    stale = re.compile(r"^\s*MAX_CALL_DEADLINE_S\s*=", re.M)
    assert not [p for p in PG.rglob("*.py") if stale.search(p.read_text(encoding="utf-8"))]
    pattern = re.compile(r"^\s*GENERATION_DEADLINE_SECONDS\s*=", re.M)
    owners = sorted(
        path.relative_to(REPO).as_posix() for path in PG.rglob("*.py") if pattern.search(path.read_text(encoding="utf-8"))
    )
    assert owners == ["app/features/plan_generation/application/dispatch_budget.py"]


def test_one_call_view():
    from app.features.plan_generation.application import candidate_pipeline, candidate_runner, function_router

    assert not hasattr(function_router, "CallBudget")
    assert not hasattr(candidate_pipeline, "expected_physical_calls")
    assert not hasattr(candidate_pipeline, "DEFAULT_VERIFY_BATCH")
    assert not hasattr(candidate_runner, "_call_budget")
