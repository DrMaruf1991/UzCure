"""OP-11: CandidatePipeline._run was one function of 3,498 lines (158f200); it is a sequence of named stages.

`_run` now holds no generation logic: it builds the run state and awaits each stage method in order, and the
first stage that stops the run returns its outcome. The split was mechanical (every original line kept, in
order; values that cross a stage boundary travel on `_RunState`) and proven byte-identical on the 24-job
staging replay plus the 3 failed-job recordings: provider requests, stage sequences, findings and full
outcomes equal before and after.

THE BOUND, 300 LINES, is the result, not a target: the largest stage is `_settle_doctor_items` at 284
lines, about two thirds of it the comments that record why each rule exists. A method above the bound is
a second decision that wants its own name.
"""
from __future__ import annotations

import ast

from tests.pipeline_source import ENTRY, run_stage_names

METHOD_LINE_BOUND = 300


def _functions(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node


def test_no_function_in_the_candidate_pipeline_exceeds_the_bound():
    tree = ast.parse(ENTRY.read_text(encoding="utf-8"))
    oversized = {
        node.name: node.end_lineno - node.lineno + 1
        for node in _functions(tree)
        if node.end_lineno - node.lineno + 1 > METHOD_LINE_BOUND
    }
    assert oversized == {}, f"methods over {METHOD_LINE_BOUND} lines: {oversized}"


def test_run_is_only_the_sequence_of_its_stages():
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline

    stages = run_stage_names()
    assert len(stages) == len(set(stages)), stages
    assert all(callable(getattr(CandidatePipeline, name, None)) for name in stages), stages
    tree = ast.parse(ENTRY.read_text(encoding="utf-8"))
    run = next(node for node in _functions(tree) if node.name == "_run")
    # Strategy prefixes and comments change line count; constrain the actual orchestration.
    assignments = {target.id for node in run.body if isinstance(node, ast.Assign)
                   for target in node.targets if isinstance(target, ast.Name)}
    assert assignments == {"run", "three_stage", "single_llm", "head"}
    calls = [node for node in ast.walk(run) if isinstance(node, ast.Call)]
    assert all(isinstance(node.func, ast.Name) and node.func.id in {
        "_RunState", "patient_identity_scope", "stage", "AssertionError"} for node in calls)
    # Every state-taking method must be reachable from a scheduled stage.
    # A stage may delegate its explicit strategy branch to a state-taking helper.
    stage_like = {
        node.name
        for node in _functions(tree)
        if node.args.args[1:2] and node.args.args[1].arg == "run"
    }
    reachable = set(stages)
    while True:
        called = {call.func.attr for node in _functions(tree) if node.name in reachable
                  for call in ast.walk(node) if isinstance(call, ast.Call)
                  and isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name)
                  and call.func.value.id == "self" and call.func.attr in stage_like}
        if called <= reachable:
            break
        reachable.update(called)
    assert stage_like == reachable, sorted(stage_like ^ reachable)
