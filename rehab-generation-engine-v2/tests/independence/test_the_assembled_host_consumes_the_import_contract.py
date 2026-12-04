"""Every host consumer recorded in the import contract is present in the host this release assembles.

host-integration/host_import_contract.json records, per engine module, the names a host file imports and
where (scripts/build_host_import_contract.py, from a host checkout). test_host_import_contract.py proves the
ENGINE still binds every recorded name; nothing proved the HOST under release still imports them. When it
does not, the engine capability behind that import is unreachable in the running system and no other test
notices.

THE DEFECT THIS GUARDS (R8, measured LIVE on staging 2026-10-09, read-only): 959 exercise videos are
transport-verified with a content hash, 0 carry a recorded content review, and even a recorded approval could
never reach a plan: the release host d46ba5a1 lacks aa1abb68 + 2908ad6c, the registry video-review half that
serves the video under review from its managed object and registers it as one
(catalogue_media.admit_catalogue_registration / stage_catalogue_object / register_catalogue_object). The
staging container has no caller of register_catalogue_object at all, so native plan admission
(registry_binding.py NATIVE_MEDIA_ADMISSION_UNAVAILABLE) is the only possible outcome. 13 recorded host
imports were missing from d46ba5a1; the release gate passed 17092/0/0 regardless.

Runs where the host is laid over this engine (the assembled backend, RUN_RELEASE_GATES=1 as the gate sets).
A failure names each recorded consumer the host lacks. Restore the dropped host change, or, when the host
removed the consumer on purpose, rebuild the contract from that host (scripts/build_host_import_contract.py).
"""
import ast
import json
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = ROOT / "host-integration" / "host_import_contract.json"


def _imports(path: Path) -> set[tuple[str, str]]:
    """(module, name) pairs a file imports anywhere, including function-local imports."""
    pairs: set[tuple[str, str]] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            pairs.update((node.module, alias.name) for alias in node.names)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                module, _, name = alias.name.rpartition(".")
                if module:
                    pairs.add((module, name))
    return pairs


def unconsumed(root: Path, contract: dict) -> list[str]:
    missing = []
    cache: dict[Path, set[tuple[str, str]] | None] = {}
    for module, names in contract.items():
        for name, site in names.items():
            relative = site.split(":", 1)[0]
            # `main` entries are modules the host RUNS (python -m, bootstrap stages), not imports.
            if name == "main" or not relative.endswith(".py"):
                continue
            path = root / relative
            if path not in cache:
                cache[path] = _imports(path) if path.is_file() else None
            found = cache[path]
            if found is None:
                missing.append(f"{module}.{name} <- {site} (host file absent)")
            elif (module, name) not in found:
                missing.append(f"{module}.{name} <- {site} (not imported there)")
    return missing


@pytest.mark.skipif(os.getenv("RUN_RELEASE_GATES") != "1",
                    reason="checks the assembled host; the release gate sets RUN_RELEASE_GATES=1")
def test_every_recorded_host_consumer_exists_in_the_assembled_host():
    missing = unconsumed(ROOT, json.loads(CONTRACT.read_text(encoding="utf-8")))
    assert missing == [], (
        f"{len(missing)} recorded host consumer(s) are missing from the assembled host; the engine capability "
        "behind each is unreachable at runtime:\n" + "\n".join(missing))


def test_the_check_sees_a_dropped_consumer_and_a_present_one(tmp_path):
    site = tmp_path / "app" / "api" / "endpoints" / "reviewer.py"
    site.parent.mkdir(parents=True)
    contract = {"app.engine.catalogue": {"register": "app/api/endpoints/reviewer.py:9"}}
    site.write_text("def route():\n    from app.engine.catalogue import register\n    return register\n", encoding="utf-8")
    assert unconsumed(tmp_path, contract) == []
    site.write_text("def route():\n    return None\n", encoding="utf-8")
    assert unconsumed(tmp_path, contract) == ["app.engine.catalogue.register <- app/api/endpoints/reviewer.py:9 (not imported there)"]
    site.unlink()
    assert unconsumed(tmp_path, contract) == ["app.engine.catalogue.register <- app/api/endpoints/reviewer.py:9 (host file absent)"]
