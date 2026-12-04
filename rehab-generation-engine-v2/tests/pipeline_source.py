"""The candidate pipeline's source, for the tests that read it.

`application/candidate_pipeline.py` is the public entry. Its module-level helpers
and most of `CandidatePipeline`'s methods live in `application/pipeline/`. A test
that asserts what the pipeline's code says must read all of it, so it reads it
here, in the order the single file had: the helpers, the entry module (`run`
and `_run`), then the method mixins.

Every module in the package must be listed below and every listed module must
exist; otherwise every reader fails. A new module cannot escape a source guard.
"""
from __future__ import annotations

from pathlib import Path

APPLICATION = Path(__file__).resolve().parents[1] / "app" / "features" / "plan_generation" / "application"
ENTRY = APPLICATION / "candidate_pipeline.py"
PACKAGE = APPLICATION / "pipeline"

# Module-level helpers (they stood before the class), by where each one's first
# definition stood in candidate_pipeline.py.
BEFORE_ENTRY: tuple[str, ...] = (
    "assessment.py",
    "verify_support.py",
    "outcome.py",
    "registry_binding.py",
    "registry_dose_support.py",
    "plan_body.py",
    "claim_paths.py",
    "plan_metadata.py",
    "registry_orchestration.py",
    "registry_refinement.py",
)
# CandidatePipeline method groups, in the order they stood after `_run`.
AFTER_ENTRY: tuple[str, ...] = ("verification.py", "admission.py", "sources.py")


def pipeline_files() -> list[Path]:
    """The pipeline's source files in reading order."""
    listed = set(BEFORE_ENTRY) | set(AFTER_ENTRY)
    present = {p.name for p in PACKAGE.glob("*.py")} - {"__init__.py"} if PACKAGE.is_dir() else set()
    assert present == listed, (
        f"pipeline modules no source guard reads: {sorted(present - listed)}; "
        f"listed but missing: {sorted(listed - present)}"
    )
    return [PACKAGE / name for name in BEFORE_ENTRY] + [ENTRY] + [PACKAGE / name for name in AFTER_ENTRY]


def pipeline_repo_paths() -> list[str]:
    """The same files as repository-relative POSIX paths."""
    root = APPLICATION.parents[3]
    return [path.relative_to(root).as_posix() for path in pipeline_files()]


def pipeline_source() -> str:
    """All of the pipeline's source text, in reading order."""
    return "\n".join(path.read_text(encoding="utf-8") for path in pipeline_files())


def run_stage_names() -> list[str]:
    """The stage methods `CandidatePipeline._run` awaits, in the order it awaits them (OP-11)."""
    import ast

    tree = ast.parse(ENTRY.read_text(encoding="utf-8"))
    pipeline = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "CandidatePipeline")
    run = next(n for n in pipeline.body if getattr(n, "name", "") == "_run")
    loop = next(n for n in ast.walk(run) if isinstance(n, ast.For))
    # The experiment selects one named prefix, followed by the shared tail.
    # Read both declared prefixes so no stage can escape the source guards.
    prefixes = {node.targets[0].id: node.value for node in run.body
                if isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.Tuple)}
    choice = next(node.value for node in run.body if isinstance(node, ast.Assign)
                  and any(isinstance(target, ast.Name) and target.id == "head" for target in node.targets))
    assert isinstance(choice, ast.IfExp), "the strategy prefix must be an explicit choice"
    names = []
    for element in loop.iter.elts:
        if isinstance(element, ast.Starred):
            assert isinstance(element.value, ast.Name) and element.value.id == "head"
            for branch in (choice.body, choice.orelse):
                assert isinstance(branch, ast.Name) and branch.id in prefixes
                names.extend(item.attr for item in prefixes[branch.id].elts)
        else:
            assert isinstance(element, ast.Attribute)
            names.append(element.attr)
    return list(dict.fromkeys(names))


def run_source() -> str:
    """What `_run` did as one function: its stage methods' source, dedented, in the order it runs them."""
    import inspect
    import textwrap

    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline

    return "\n".join(
        textwrap.dedent(inspect.getsource(getattr(CandidatePipeline, name))) for name in run_stage_names()
    )
