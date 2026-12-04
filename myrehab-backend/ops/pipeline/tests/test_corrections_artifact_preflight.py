"""Execute the root entrypoint's actual data validator, without Docker or deployment."""
import hashlib
import json
from pathlib import Path
import re

import pytest


ENTRY = Path(__file__).resolve().parents[1] / "myrehab-deploy-prod-release.sh"


def validate(tmp_path, mutation=None, enabled=True):
    artifacts = tmp_path / "artifacts"
    stage = tmp_path / "stage"
    artifacts.mkdir()
    stage.mkdir()
    dm = {}
    for key in ("vector_cache_file", "legacy_old_snapshot_file", "legacy_latest_snapshot_file",
                "legacy_bindings_file", "zero_jobs_sql_file"):
        dm[key] = key + ".json"
        (artifacts / dm[key]).write_bytes(b"{}")
    digest = hashlib.sha256(b"{}").hexdigest()
    dm.update(vector_cache_sha256=digest, legacy_bindings_sha256=digest,
              legacy_old_hash="a" * 64, legacy_latest_hash="b" * 64)
    corr = dict(enabled=enabled, tx_module_file="transaction.py", patches_file="patches.jsonl",
                correction_manifest_file="corrections.json", inverse_patches_file="inverse.jsonl",
                tx_module_sha256=digest, patches_sha256=digest, inverse_patches_sha256=digest,
                expected_changed=1, expected_pending_review=0, expected_graph_rows=0)
    for key in ("tx_module_file", "patches_file", "inverse_patches_file"):
        (artifacts / corr[key]).write_bytes(b"{}")
    (artifacts / corr["correction_manifest_file"]).write_text(
        json.dumps({"patches_sha256": digest}), encoding="utf-8")
    dm["registry_corrections"] = corr
    if mutation:
        mutation(dm, artifacts)
    raw = ENTRY.read_text(encoding="utf-8")
    # Executed verbatim from the maintained root entrypoint; no surrogate validator.
    source = raw[raw.index("def stage_plain_file("):raw.index("\nout_doc = {")]
    def must_be_inside(path, label):
        path.relative_to(artifacts)
    env = dict(pathlib=__import__("pathlib"), os=__import__("os"), json=json,
               hashlib=hashlib, art_dir=artifacts, staged_data_dir=stage, dm=dm,
               must_be_inside=must_be_inside, hex64=re.compile(r"^[0-9a-f]{64}$"),
               sha256_lf=lambda b: hashlib.sha256(b.replace(b"\r\n", b"\n")).hexdigest())
    exec(compile(source, str(ENTRY), "exec"), env)
    return env["resolved_corr"]


def test_complete_forward_and_inverse_are_staged(tmp_path):
    result = validate(tmp_path)
    assert result["enabled"] is True
    assert Path(result["inverse_patches_file"]).read_bytes() == b"{}"
    assert result["inverse_patches_sha256"] == hashlib.sha256(b"{}").hexdigest()


@pytest.mark.parametrize("missing", ["inverse_patches_file", "inverse_patches_sha256"])
def test_missing_rollback_artifact_is_rejected(tmp_path, missing):
    with pytest.raises(SystemExit, match="inverse_patches"):
        validate(tmp_path, lambda dm, _: dm["registry_corrections"].pop(missing))


@pytest.mark.parametrize("bad", [None, "", "../inverse.jsonl", "missing.jsonl"])
def test_invalid_inverse_filename_is_rejected(tmp_path, bad):
    with pytest.raises(SystemExit, match="inverse_patches"):
        validate(tmp_path, lambda dm, _: dm["registry_corrections"].update(inverse_patches_file=bad))


@pytest.mark.parametrize("bad", [None, "", "not-a-hash", "0" * 64])
def test_invalid_inverse_pin_is_rejected(tmp_path, bad):
    with pytest.raises(SystemExit, match="inverse_patches"):
        validate(tmp_path, lambda dm, _: dm["registry_corrections"].update(inverse_patches_sha256=bad))


def test_inverse_bytes_tampered_is_rejected(tmp_path):
    with pytest.raises(SystemExit, match="inverse_patches"):
        validate(tmp_path, lambda dm, artifacts: (artifacts / "inverse.jsonl").write_bytes(b"tampered"))


@pytest.mark.parametrize("absent", [False, True])
def test_code_only_release_does_not_require_inverse(tmp_path, absent):
    def mutate(dm, artifacts):
        if absent:
            dm.pop("registry_corrections")
        else:
            dm["registry_corrections"] = {"enabled": False}
    assert validate(tmp_path, mutate) == {"enabled": False}
