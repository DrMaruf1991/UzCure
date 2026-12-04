"""Every third-party module a test imports is declared, so the gate runs on what ships.

2026-10-09: the full gate moved to a runner derived FROM the pinned release image
(release packages + requirements-dev.txt only). Two test files failed collection
on `import yaml`: PyYAML was declared nowhere, and the old runner (built
2026-10-01, with drifted versions of starlette, oauthlib and PyJWT) had it by
accident. An undeclared test dependency hides until the runner changes; this
guard names it at once.
"""

from __future__ import annotations

import ast
import re
import sys
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# Repository modules, wherever they live (tests add scripts/ and deploy/ paths to
# sys.path): a name that is a file or package in this tree is not third party.
LOCAL = {p.name for p in ROOT.iterdir() if p.is_dir()} | {
    p.stem for p in ROOT.rglob("*.py") if ".git" not in p.parts and "site-packages" not in p.parts
}


def _declared() -> set[str]:
    names = set()
    for file in ("requirements.lock", "requirements-dev.txt"):
        path = ROOT / file
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            match = re.match(r"\s*([A-Za-z0-9_.\-]+)\s*(?:\[[^\]]*\])?\s*==", line)
            if match:
                names.add(match.group(1).lower().replace("_", "-"))
    return names


def _test_imports() -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for path in (ROOT / "tests").rglob("*.py"):
        siblings = {p.stem for p in path.parent.glob("*.py")} | {p.name for p in path.parent.iterdir() if p.is_dir()}
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                modules = [node.module]
            else:
                continue
            for module in modules:
                top = module.split(".")[0]
                if top in sys.stdlib_module_names or top in LOCAL or top in siblings or top == "__future__":
                    continue
                found.setdefault(top, []).append(str(path.relative_to(ROOT)))
    return found


def test_every_third_party_test_import_is_declared():
    declared = _declared()
    by_module = metadata.packages_distributions()
    undeclared = {}
    for module, files in sorted(_test_imports().items()):
        dists = {d.lower().replace("_", "-") for d in by_module.get(module, [])}
        if not dists or not dists & declared:
            undeclared[module] = sorted(set(files))[:3]
    assert not undeclared, (
        "test imports with no declared distribution (requirements.lock / requirements-dev.txt): "
        f"{undeclared}"
    )
