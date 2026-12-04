"""A required API collection is owned source; generation cannot erase human files."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]


def _generator():
    spec = importlib.util.spec_from_file_location("bruno_owned_artifact", ROOT / "scripts/generate_bruno_collection.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_collection_is_owned_source_available_in_a_plain_archive():
    modules = ROOT / ".gitmodules"
    assert not modules.exists() or '[submodule "Bruno"]' not in modules.read_text(encoding="utf-8")
    assert (ROOT / "Bruno/bruno.json").is_file(), "The required collection must travel in the host archive"


def test_generation_compares_owned_bytes_and_refuses_missing_changed_or_extra_files(tmp_path):
    generator = _generator()
    actual, expected = tmp_path / "actual", tmp_path / "expected"
    for root in (actual, expected):
        (root / "01 Auth and Session").mkdir(parents=True)
        (root / "bruno.json").write_text("{}\n", encoding="utf-8")
        (root / "01 Auth and Session/login.bru").write_text("reviewed request\n", encoding="utf-8")
    assert generator.collection_differences(actual, expected) == []
    (actual / "01 Auth and Session/login.bru").write_text("changed request\n", encoding="utf-8")
    assert generator.collection_differences(actual, expected) == ["changed: 01 Auth and Session/login.bru"]
    (actual / "bruno.json").unlink()
    (actual / "01 Auth and Session/extra.bru").write_text("extra\n", encoding="utf-8")
    assert generator.collection_differences(actual, expected) == [
        "changed: 01 Auth and Session/login.bru", "extra: 01 Auth and Session/extra.bru", "missing: bruno.json"
    ]


def test_regeneration_preserves_human_files_and_ignores_them_in_generated_comparison(tmp_path):
    generator = _generator()
    for name in (".env", "README.md", "environments/Private.bru", "99 Sandbox/local.bru"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("human owned\n", encoding="utf-8")
    (tmp_path / "01 Old Folder").mkdir()
    (tmp_path / "01 Old Folder/old.bru").write_text("generated old\n", encoding="utf-8")
    (tmp_path / "bruno.json").write_text("generated old\n", encoding="utf-8")
    generator.clear_generated(tmp_path)
    assert not (tmp_path / "01 Old Folder").exists()
    assert not (tmp_path / "bruno.json").exists()
    assert generator.generated_bytes(tmp_path) == {}
    for name in (".env", "README.md", "environments/Private.bru", "99 Sandbox/local.bru"):
        assert (tmp_path / name).read_text(encoding="utf-8") == "human owned\n"


def test_generated_artifact_uses_the_same_bytes_on_windows_and_linux(tmp_path):
    generator = _generator()
    generator.write_health(tmp_path)
    generator.write_sandbox(tmp_path)
    assert all(b"\r" not in path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()), "Fresh generated artifact must use LF on every host"


def test_empty_variables_have_no_trailing_space_and_typed_values_are_preserved():
    generator = _generator()
    block = generator.dict_block("vars", [("empty", "", True), ("typed", "intentional trailing ", True)])
    assert "  empty:\n" in block
    assert "  typed: intentional trailing \n" in block, "Formatting cannot trim a typed request value"
    environment = generator.environment_bru("Local", {"baseUrl": "http://localhost:8000", "empty": ""}, "")
    assert "  empty:\n" in environment
    assert not any(line.endswith(": ") for line in environment.splitlines())


def test_fresh_collection_scaffold_never_targets_a_live_server_or_assumes_record_ids():
    generator = _generator()
    assert generator.ENVIRONMENTS, "A fresh collection needs an explicit safe local environment"
    for _, base, _ in generator.ENVIRONMENTS:
        assert urlsplit(base["baseUrl"]).hostname in {"localhost", "127.0.0.1", "::1"}
    assert all(value == "" for key, value in generator.ID_SEEDS.items() if key.endswith("Id"))
