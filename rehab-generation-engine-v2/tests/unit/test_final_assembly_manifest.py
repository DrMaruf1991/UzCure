import importlib.util
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "final_manifest", ROOT / "host-integration/final_manifest.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_manifest_identifies_final_overlay_and_detects_changes(tmp_path):
    (tmp_path / "ASSEMBLY.txt").write_text("host=base\nengine=overlay\n", encoding="utf-8")
    (tmp_path / "app.py").write_text("final patched code", encoding="utf-8")
    module.write(tmp_path)
    assert module.verify(tmp_path) == 2
    (tmp_path / "app.py").write_text("changed after assembly", encoding="utf-8")
    with pytest.raises(ValueError, match="identity mismatch"):
        module.verify(tmp_path)


def test_added_or_removed_files_invalidate_manifest(tmp_path):
    (tmp_path / "ASSEMBLY.txt").write_text("host=base\nengine=overlay\n", encoding="utf-8")
    module.write(tmp_path)
    (tmp_path / "extra.py").write_text("unexpected", encoding="utf-8")
    with pytest.raises(ValueError):
        module.verify(tmp_path)
    (tmp_path / "extra.py").unlink()
    (tmp_path / "ASSEMBLY.txt").unlink()
    with pytest.raises(ValueError):
        module.verify(tmp_path)
