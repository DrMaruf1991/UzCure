"""Every helper a test uses from another test module exists (assembled tree).

Release gate full-1adf018-01 (2026-10-09): fork A renamed a gate helper to its
three-call form, and the engine patch that rewrites the host's process-loss gate
(host-integration/rc1-shutdown-drain.patch) still called the old name. The call
sits inside a test body, so collection passed and it surfaced only when that one
gate ran, deep into a two-hour suite. This static check (AST, imports nothing)
names such a reference at once.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_CACHE: dict[Path, set[str]] = {}


def _defined(path: Path) -> set[str]:
    """Top-level names a module defines or imports."""
    if path not in _CACHE:
        names: set[str] = set()
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            tree = ast.Module(body=[], type_ignores=[])
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    names.update(n.id for n in ast.walk(target) if isinstance(n, ast.Name))
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                names.update((alias.asname or alias.name).split(".")[0] for alias in node.names)
        _CACHE[path] = names
    return _CACHE[path]


def _test_module_aliases(tree: ast.Module) -> dict[str, Path]:
    aliases: dict[str, Path] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("tests"):
            for alias in node.names:
                target = ROOT.joinpath(*node.module.split("."), f"{alias.name}.py")
                if target.exists():
                    aliases[alias.asname or alias.name] = target
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("tests.") and alias.asname:
                    target = ROOT.joinpath(*alias.name.split(".")).with_suffix(".py")
                    if target.exists():
                        aliases[alias.asname] = target
    return aliases


def test_every_attribute_used_on_an_imported_test_module_exists():
    problems: set[str] = set()
    for path in (ROOT / "tests").rglob("*.py"):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        aliases = _test_module_aliases(tree)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id in aliases
                and node.attr not in _defined(aliases[node.value.id])
            ):
                problems.add(
                    f"{path.relative_to(ROOT)}:{node.lineno} {node.value.id}.{node.attr} "
                    f"is not defined in {aliases[node.value.id].relative_to(ROOT)}"
                )
    assert not problems, "stale test-module references:\n" + "\n".join(sorted(problems))
