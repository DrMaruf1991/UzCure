"""The assembled image must execute the actual strict runtime asset loader."""
import ast
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
OVERLAY = ROOT / "ops/releases/backend-overlay"
PACKET = Path("data/registry-import/registry_source_enrichment_v1.json")
FROZEN = Path("alembic/frozen/registry_source_enrichment_v1_20261129.json")


@pytest.mark.parametrize("converted", [None, PACKET, FROZEN])
def test_runtime_enrichment_bytes(tmp_path, monkeypatch, converted):
    name = "app.services.registry_source_enrichment"
    spec = importlib.util.spec_from_file_location(name, OVERLAY / "app/services/registry_source_enrichment.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(module, "ENRICHMENT_JSON", tmp_path / PACKET)
    for path in (PACKET, FROZEN):
        data = (OVERLAY / path).read_bytes()
        destination = tmp_path / path
        destination.parent.mkdir(parents=True)
        destination.write_bytes(data.replace(b"\n", b"\r\n") if path == converted else data)
    verifier = ROOT / "ops/pipeline/verify_assembled_overlay_runtime.py"
    source = ast.parse(verifier.read_text(encoding="utf8"))
    probe = next(n.value.value for n in source.body if isinstance(n, ast.Assign) and n.targets[0].id == "PROBE_BACKEND")
    function = next(n for n in ast.parse(probe).body if isinstance(n, ast.FunctionDef) and n.name == "_verify_enrichment_packet")
    env = {"root": tmp_path}
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(verifier), "exec"), env)
    if converted:
        with pytest.raises(module.EnrichmentError, match="hash mismatch"):
            env["_verify_enrichment_packet"]()
    else:
        assert env["_verify_enrichment_packet"]() == len(module.enrichments_by_id())
