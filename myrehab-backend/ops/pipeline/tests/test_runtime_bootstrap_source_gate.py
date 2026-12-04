"""Exercise the maintained image gate and actual startup source-hash function."""
import ast
import csv
import hashlib
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import pytest

ROOT = Path(__file__).resolve().parents[3]
VERIFY = ROOT / 'ops/pipeline/verify_assembled_overlay_runtime.py'


def helper():
    spec = importlib.util.spec_from_file_location('runtime_gate', VERIFY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    tree = ast.parse(module.PROBE_BACKEND)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == '_verify_bootstrap_catalogue')
    return node, tree


@pytest.mark.parametrize('stale', [False, True])
def test_delivered_source_pin_is_executed_not_just_imported(tmp_path, stale):
    # Exact maintained source_rows body, real CSV bytes and SHA guard. The
    # downstream text/row validators are outside this narrow hash regression.
    script = ROOT / 'app/scripts/provision_canonical_registry.py'
    tree = ast.parse(script.read_text(encoding='utf8'))
    source = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'source_rows')
    csv_path = tmp_path / 'catalogue.csv'
    csv_path.write_bytes(b'ExerciseID\nONE\n')
    expected = hashlib.sha256(csv_path.read_bytes()).hexdigest()
    scope = {'hashlib': hashlib, 'CATALOGUE_PATH': csv_path,
             'CATALOGUE_SHA256': '0'*64 if stale else expected,
             'read_rows': lambda p: list(csv.DictReader(p.read_text().splitlines())),
             'validate_rows': lambda *a, **k: None,
             'reviewed_exercise_text': lambda: {'ONE': {}}}
    exec(compile(ast.Module(body=[source], type_ignores=[]), str(script), 'exec'), scope)
    bootstrap = SimpleNamespace(source_rows=scope['source_rows'])
    node, _ = helper()
    def imported(name):
        assert name == 'app.scripts.provision_canonical_registry'
        return bootstrap
    gate = {'importlib': SimpleNamespace(import_module=imported)}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(VERIFY), 'exec'), gate)
    if stale:
        with pytest.raises(ValueError, match='Canonical registry bootstrap hash mismatch'):
            gate['_verify_bootstrap_catalogue']()
    else:
        assert gate['_verify_bootstrap_catalogue']() == 1


def test_gate_call_is_unconditional_in_shared_backend_and_rescue_probe():
    _, tree = helper()
    call = next(n for n in tree.body if isinstance(n, ast.Try) and
                any(isinstance(x, ast.Assign) and isinstance(x.value, ast.Call) and
                    isinstance(x.value.func, ast.Name) and x.value.func.id == '_verify_bootstrap_catalogue'
                    for x in n.body))
    assert call.handlers
    raw = VERIFY.read_text(encoding='utf8')
    assert 'for cname in ("backend", "backend-rescue")' in raw
