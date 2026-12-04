"""The generated host contract names consumers that survive assembly."""
import importlib.util
import json
from pathlib import Path
import sys


def test_removed_consumer_is_not_recorded_but_retained_consumer_is(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("contract_generator", root / "scripts/build_host_import_contract.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    engine = tmp_path / "engine"
    host = tmp_path / "host"
    (engine / "host-integration").mkdir(parents=True)
    (host / "app").mkdir(parents=True)
    (engine / "host-integration/engine-removed-files.txt").write_text(
        "remove\tapp/retired.py\tfixture\tretired adapter\n", encoding="utf-8")
    (host / "app/retired.py").write_text("from app.engine import retired_symbol\n", encoding="utf-8")
    (host / "app/retained.py").write_text("from app.engine import retained_symbol\n", encoding="utf-8")
    output = engine / "host-integration/host_import_contract.json"
    monkeypatch.setattr(module, "ROOT", engine)
    monkeypatch.setattr(module, "OUT", output)
    monkeypatch.setattr(module, "_carried", lambda: {"app/engine.py"})
    monkeypatch.setattr(sys, "argv", ["generator", str(host)])
    module.main()
    assert json.loads(output.read_text(encoding="utf-8")) == {
        "app.engine": {"retained_symbol": "app/retained.py:1"}}
