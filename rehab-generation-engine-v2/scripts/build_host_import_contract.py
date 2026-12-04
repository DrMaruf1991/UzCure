#!/usr/bin/env python3
"""Record every symbol a HOST module imports from a module this engine carries (host import contract).

The assembled backend is the host (myrehab-backend 6a240767) with this repository's files laid over it
(host-integration/assemble.sh). A host file this repository does not carry keeps the host's copy, and that copy
imports names from shared modules this repository rewrites. Deleting such a name here breaks the host only when
the host path runs — v2's own suite never imports those host files. Measured 2026-10-05: spec-A removed
`cached_evidence_store.bulk_ingest_common_conditions`, still imported by host
`app/api/endpoints/admin_evidence_cache.py:69` and `app/services/background_scheduler.py:495`.

It also records each carried module the host runs with `python -m` from start.sh, start-mobile.sh or its deploy
script, as the name `main` (2026-10-06: v2 carries the registry provisioner and integrity gate, which no host
module imports but start.sh and the deploy run), and each carried module the host's startup coordinator runs as a
stage (app/scripts/bootstrap.py, 2026-10-07: the stages left start.sh for the coordinator).

Usage: python scripts/build_host_import_contract.py <path-to-host-checkout>
Writes host-integration/host_import_contract.json (module -> sorted names, with one importing host file each).
"""
from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "host-integration" / "host_import_contract.json"
HOST_ENTRY_POINTS = ("start.sh", "start-mobile.sh", "deploy/hetzner/deploy/myrehab-deploy")
# start.sh runs one coordinator (`python -m app.scripts.bootstrap`), which runs each startup stage
# in-process by module name (runpy) under the migration lock. Those stage names are entry points too.
HOST_STAGE_COORDINATORS = ("app/scripts/bootstrap.py",)
_PYTHON_M = re.compile(r"\s-m\s+(app(?:\.[A-Za-z_][A-Za-z0-9_]*)+)")
_MODULE_NAME = re.compile(r"app(?:\.[A-Za-z_][A-Za-z0-9_]*)+")


def _carried() -> set[str]:
    out = subprocess.run(["git", "ls-files", "app"], cwd=ROOT, check=True, capture_output=True, text=True).stdout
    return {p for p in out.split() if p.endswith(".py")}


def _module_file(module: str, carried: set[str]) -> str | None:
    base = module.replace(".", "/")
    for candidate in (f"{base}.py", f"{base}/__init__.py"):
        if candidate in carried:
            return candidate
    return None


def main() -> None:
    host = Path(sys.argv[1]).resolve()
    carried = _carried()
    # Assembly deliberately removes retired host files after overlaying the
    # engine. Their imports are not consumers in the resulting application.
    removed = {
        fields[1]
        for line in (ROOT / "host-integration/engine-removed-files.txt").read_text(encoding="utf-8").splitlines()
        if len(fields := line.split("\t")) >= 2 and fields[0] == "remove"
    }
    contract: dict[str, dict[str, str]] = {}
    for path in sorted((host / "app").rglob("*.py")):
        rel = path.relative_to(host).as_posix()
        if rel in carried or rel in removed:
            continue  # this repository's copy replaces it; its imports are tested here
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom) or not node.module or node.level:
                continue
            target = _module_file(node.module, carried)
            if target is None:
                continue
            for alias in node.names:
                if alias.name == "*":
                    continue
                submodule = f"{node.module}.{alias.name}"
                if (host / (submodule.replace(".", "/") + ".py")).exists() or (
                    host / submodule.replace(".", "/") / "__init__.py"
                ).exists():
                    # A submodule: the assembled tree keeps the host's file unless this repository carries it.
                    # A carried one is still consumed by this host import (`from app.services import
                    # teach_back`), so it is recorded as a name of its package: the reachability guard
                    # (tests/independence/test_every_engine_module_is_reachable.py) roots on it. F-05 found the
                    # gap: once the engine stopped importing app.services.teach_back itself, the host's
                    # teach_back_api.py was the only consumer and the contract did not show it.
                    if _module_file(submodule, carried) is None:
                        continue
                contract.setdefault(node.module, {}).setdefault(alias.name, f"{rel}:{node.lineno}")
    # A carried module the host RUNS: `python -m <module>` in its start scripts or its deploy script executes
    # the module's main() (start.sh provisions the registry, the deploy runs the integrity gate).
    for rel in HOST_ENTRY_POINTS:
        path = host / rel
        if not path.exists():
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if "python" not in line:
                continue
            for match in _PYTHON_M.finditer(line):
                if _module_file(match.group(1), carried) is not None:
                    contract.setdefault(match.group(1), {}).setdefault("main", f"{rel}:{lineno} (python -m)")
    for rel in HOST_STAGE_COORDINATORS:
        path = host / rel
        if not path.exists():
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                    and _MODULE_NAME.fullmatch(node.value) and _module_file(node.value, carried) is not None):
                contract.setdefault(node.value, {}).setdefault("main", f"{rel}:{node.lineno} (bootstrap stage)")
    OUT.write_text(json.dumps({m: dict(sorted(n.items())) for m, n in sorted(contract.items())},
                              indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(f"{sum(len(v) for v in contract.values())} names from {len(contract)} carried modules -> {OUT}")


if __name__ == "__main__":
    main()
