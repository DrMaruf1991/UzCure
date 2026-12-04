"""Load the separately supplied first-party test tool by its declared bytes.

This is a harness input, not a PyPI dependency or an ambient sys.path import.
The release harness independently pins the same source in its tool manifest.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import sys
from types import ModuleType

CLIENT_PATH = Path("/gate-tools/gate_pg_fault_client.py")
DECLARATION = Path(__file__).resolve().parents[1] / "gate-pg-fault-client.json"


def _load(declaration: Path, expected_path: Path) -> ModuleType:
    data = json.loads(declaration.read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or set(data) != {"schema", "path", "sha256"}
            or data["schema"] != "gate-pg-fault-client/1"
            or data["path"] != expected_path.as_posix()
            or not isinstance(data["sha256"], str)
            or re.fullmatch(r"[0-9a-f]{64}", data["sha256"]) is None):
        raise ValueError("Invalid declared first-party fault client input")
    if expected_path.is_symlink() or expected_path.resolve(strict=True) != expected_path:
        raise ValueError("Fault client input is not its exact declared source path")
    source = expected_path.read_bytes()
    if hashlib.sha256(source).hexdigest() != data["sha256"]:
        raise ValueError("Fault client source differs from its declared hash")
    # Execute the bytes just verified, never a second read or a same-name import.
    name = "_uzcure_declared_gate_pg_fault_client"
    module = ModuleType(name)
    module.__file__ = str(expected_path)
    sys.modules[name] = module  # dataclasses resolve their defining module here.
    try:
        exec(compile(source, str(expected_path), "exec"), vars(module))
        if (not isinstance(getattr(module, "FaultClient", None), type)
                or not callable(getattr(module.FaultClient, "from_environment", None))
                or not isinstance(getattr(module, "FaultError", None), type)
                or not issubclass(module.FaultError, Exception)):
            raise ValueError("Declared fault client does not implement its protocol")
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


def load_fault_client():
    module = _load(DECLARATION, CLIENT_PATH)
    return module.FaultClient, module.FaultError
