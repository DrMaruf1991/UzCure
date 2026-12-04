"""Every app/ module this repository carries is on a running path (C5-7, legacy modules).

The assembled backend is the host with this repository laid over it. A module here is on a running path
when the host imports it (host-integration/host_import_contract.json, rebuilt from the host by
scripts/build_host_import_contract.py) or when one of those modules, a deploy-run script (scripts/*.py) or
a migration (alembic/) or a `python -m` line that an applied host-integration patch adds (start.sh) reaches it through its imports -- at module level or inside a function, with every
parent package's __init__ that importing it executes -- or names it as a dotted string (a dynamic import).

Inventory, 2026-10-05 (fix/open47-pipeline-2), against the host tree at 6a240767 with the files
host-integration/assemble.sh removes left out: 391 carried modules; 386 reached from the engine's own entry
points (the plan-generation routes, worker and recovery the host mounts and starts, the scripts and the
migrations); 4 more kept because running host code imports them (app.api.endpoints and its gdpr router,
app.schemas.responses, app.services.circuit_breaker); 1 reached by nothing: the host's patient-consent
check module, a byte-identical copy whose only importers were tests. It is no longer carried; since
2026-10-09 the host no longer has it either (the patient consent-for-AI feature is removed). The "~20
legacy modules" of the inherited row (use_case, clinical_safety_interpreter, claim_provenance,
language_repair, ...) are not in this repository
(V2-DEFECT-INHERITANCE-LEDGER, HX F§4.2 row: absent from the 6a240767 copy and from v2).
"""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path

from tests._engine_scope import engine_python_files

ROOT = Path(__file__).resolve().parents[2]
_STRING_MODULE = re.compile(r"^(app(?:\.[A-Za-z_][A-Za-z0-9_]*)+)(?::[A-Za-z_][A-Za-z0-9_]*)?$")


def _carried() -> dict[str, str]:
    # The engine's own app/ files: the checkout's, or ENGINE_FILES.txt in the assembled backend, which
    # is a `git archive` export with no repository (`git ls-files` exit 128 there, measured 2026-10-06).
    files = [path.relative_to(ROOT).as_posix() for path in engine_python_files("app")]
    modules = {}
    for rel in files:
        if not rel.endswith(".py") or not (ROOT / rel).exists():
            continue
        parts = rel[:-3].split("/")
        if parts[-1] == "__init__":
            parts = parts[:-1]
        modules[".".join(parts)] = rel
    return modules


def _parents(name: str) -> list[str]:
    parts = name.split(".")
    return [".".join(parts[:i]) for i in range(1, len(parts) + 1)]


def _imports(path: Path, package: str, carried: dict[str, str]) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.update(_parents(alias.name))
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package.split(".")
                base = base[: len(base) - node.level + 1] if node.level > 1 else base
                module = ".".join(base + ([node.module] if node.module else []))
            else:
                module = node.module or ""
            if module:
                found.update(_parents(module))
                found.update(f"{module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            match = _STRING_MODULE.match(node.value.strip())
            if match:
                name = match.group(1)
                while name and name not in carried:
                    name = name.rpartition(".")[0]
                if name:
                    found.update(_parents(name))
    return {name for name in found if name in carried}


def _package(rel: str) -> str:
    parts = rel[:-3].split("/")
    return ".".join(parts[:-1]) if parts[-1] != "__init__" else ".".join(parts[:-1])


_PYTHON_M = re.compile(r"\bpython3?\s+-m\s+(app(?:\.[A-Za-z_][A-Za-z0-9_]*)+)")
# The host's startup coordinator runs each stage in-process by module name (runpy); a patch that adds a
# stage adds a quoted module name to it, not a `python -m` line (scripts/build_host_import_contract.py
# reads the host's own stages from the same file).
_STAGE_COORDINATORS = ("app/scripts/bootstrap.py",)
_QUOTED_MODULE = re.compile(r"[\"'](app(?:\.[A-Za-z_][A-Za-z0-9_]*)+)[\"']")


def _host_patch_runs(carried: dict[str, str]) -> set[str]:
    """Modules the host runs from a line the host-integration patches add (assemble.sh applies every one
    of them): a `python -m` line in a start script, or a stage named in the startup coordinator (DD-3 adds
    app.services.registry_clinical_metadata to app/scripts/bootstrap.py)."""
    found: set[str] = set()
    from tests.host_patches import applied_host_patches

    applied = set(applied_host_patches())
    for patch in (ROOT / "host-integration").glob("*.patch"):
        if patch.name not in applied:
            continue
        target = ""
        for line in patch.read_text(encoding="utf-8").splitlines():
            if line.startswith("+++"):
                target = line[4:].strip().removeprefix("b/")
                continue
            if not line.startswith("+"):
                continue
            names = [match.group(1) for match in _PYTHON_M.finditer(line)]
            if target in _STAGE_COORDINATORS:
                names += [match.group(1) for match in _QUOTED_MODULE.finditer(line)]
            found.update(name for module in names for name in _parents(module) if name in carried)
    return found


def unreachable_modules() -> list[str]:
    carried = _carried()
    contract = json.loads((ROOT / "host-integration" / "host_import_contract.json").read_text(encoding="utf-8"))
    roots = {name for module in contract for name in _parents(module) if name in carried}
    # `from app.services import teach_back` in a host file imports the carried SUBMODULE: the contract
    # records it as a name of its package (scripts/build_host_import_contract.py), and it is a root.
    roots |= {f"{module}.{name}" for module, names in contract.items() for name in names
              if f"{module}.{name}" in carried}
    for script in [*(ROOT / "scripts").glob("*.py"), *(ROOT / "alembic").rglob("*.py")]:
        roots |= _imports(script, "", carried)
    roots |= _host_patch_runs(carried)
    reached: set[str] = set()
    frontier = list(roots)
    while frontier:
        name = frontier.pop()
        if name in reached:
            continue
        reached.add(name)
        rel = carried[name]
        frontier.extend(dep for dep in _imports(ROOT / rel, _package(rel), carried) if dep not in reached)
    return sorted(set(carried) - reached)


def test_no_carried_module_is_off_every_running_path():
    unreachable = unreachable_modules()
    assert unreachable == [], (
        "modules no host import, script, migration or reachable module imports - delete them, or record the "
        f"host import that needs them (scripts/build_host_import_contract.py): {unreachable}"
    )
