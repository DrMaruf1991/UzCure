"""An external first-party test input cannot borrow an ambient module identity."""
import hashlib
import json
import sys
from types import ModuleType

import pytest

from tests.gates._declared_pg_fault_client import CLIENT_PATH, DECLARATION, _load


SOURCE = b'''class FaultError(Exception): pass
class FaultClient:
    @classmethod
    def from_environment(cls): return "declared bytes"
'''


def declared(tmp_path, source=SOURCE):
    path = (tmp_path / "client.py").resolve()
    path.write_bytes(source)
    contract = tmp_path / "input.json"
    contract.write_text(json.dumps({"schema": "gate-pg-fault-client/1", "path": path.as_posix(),
                                   "sha256": hashlib.sha256(source).hexdigest()}), encoding="utf-8")
    return path, contract


def test_verified_bytes_win_over_an_ambient_same_name_module(tmp_path, monkeypatch):
    path, contract = declared(tmp_path)
    monkeypatch.setitem(sys.modules, "gate_pg_fault_client", ModuleType("untrusted"))
    module = _load(contract, path)
    assert module.FaultClient.from_environment() == "declared bytes"
    assert issubclass(module.FaultError, Exception)


@pytest.mark.parametrize("field,value", [("schema", "unknown/1"), ("path", "/wrong/client.py"),
                                         ("sha256", "bad"), ("extra", "undeclared")])
def test_invalid_input_declaration_is_refused(tmp_path, field, value):
    path, contract = declared(tmp_path)
    data = json.loads(contract.read_text(encoding="utf-8"))
    data[field] = value
    contract.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid declared"):
        _load(contract, path)


def test_a_replaced_source_is_refused_before_any_code_executes(tmp_path):
    path, contract = declared(tmp_path)
    marker = tmp_path / "must-not-exist"
    path.write_text(f"from pathlib import Path\nPath({str(marker)!r}).write_bytes(b'bad')\n", encoding="utf-8")
    with pytest.raises(ValueError, match="declared hash"):
        _load(contract, path)
    assert not marker.exists()


def test_a_missing_source_is_not_an_optional_import(tmp_path):
    path, contract = declared(tmp_path)
    path.unlink()
    with pytest.raises(FileNotFoundError):
        _load(contract, path)


def test_a_byte_verified_source_still_must_implement_the_fault_protocol(tmp_path):
    path, contract = declared(tmp_path, b"FaultClient = None\nFaultError = ValueError\n")
    with pytest.raises(ValueError, match="protocol"):
        _load(contract, path)


def test_release_declaration_matches_the_independently_reviewed_harness_source():
    data = json.loads(DECLARATION.read_text(encoding="utf-8"))
    assert data == {"schema": "gate-pg-fault-client/1", "path": CLIENT_PATH.as_posix(),
                    "sha256": "75f14731beb1073e34ee0d32b3f8bb214c415f44d0321c64e7ace019707f670e"}
