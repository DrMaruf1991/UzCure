"""Correction transport accepts reproducible source timestamps without changing bytes."""
import os
import sys
import zipfile
from pathlib import Path
import pytest

@pytest.mark.parametrize("timestamp", [0, 315532799, 1700000000])
def test_real_transport_handles_reproducible_file_timestamps(tmp_path, monkeypatch, timestamp):
    source = (Path(__file__).parents[1] / "release-prod-orchestrate.sh").read_text()
    snippet = source.split("import pathlib, sys, zipfile\n", 1)[1].split("\nPY", 1)[0]
    snippet = "import pathlib, sys, zipfile\n" + snippet
    files = [tmp_path / name for name in ("cli.py", "tx.py", "payload.jsonl")]
    values = [b"# CLI bytes\n", b"# transaction bytes\n", b'{"row":"original"}\n']
    for path, value in zip(files, values):
        path.write_bytes(value)
        os.utime(path, (timestamp, timestamp))
    archive = tmp_path / "transport.zip"
    monkeypatch.setattr(sys, "argv", ["-", str(archive), *map(str, files)])
    exec(compile(snippet, "actual-correction-transport", "exec"), {})
    with zipfile.ZipFile(archive) as result:
        assert result.namelist() == ["registry_corrections_cli.py", "transaction.py", "patches.jsonl"]
        assert [result.read(name) for name in result.namelist()] == values
        assert all(info.date_time[0] >= 1980 for info in result.infolist())
