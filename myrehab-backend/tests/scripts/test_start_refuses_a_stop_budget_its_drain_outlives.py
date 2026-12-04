"""The image refuses to serve under a stop budget its drain would outlive (RC-027, ship order).

The guard in myrehab-deploy is rsynced with the compose file, the image ships separately: an
old deploy script would roll a 300 s-drain image out under a 40 s compose with no check at
all. The image cannot observe its container's real stop timeout - measured on the gate host:
`docker run --stop-timeout 77` exposes 77 in neither the environment, /proc/1, the cgroup
files nor a Docker socket (none is mounted). So the compose file declares it to the
container from the same YAML node as stop_grace_period (anchor; test_deploy_stop_budget_
outlasts_the_drain proves they are one value), and start.sh refuses, before migrating or
serving, unless the declared budget outlasts gunicorn's --graceful-timeout + 10 s. A
container started without the declaration (an old compose file, a hand `docker run`) has
Docker's 10 s default and is refused. Only the gunicorn (production) branch is checked.

The real start.sh runs in bash; gunicorn and python are recorders on PATH.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
BASH = "C:/Program Files/Git/bin/bash.exe" if os.name == "nt" else shutil.which("bash")


def _start(tmp_path: Path, declared: str | None, *, role: str = "full"):
    assert BASH, "bash is required"
    stubs = tmp_path / "bin"
    stubs.mkdir()
    for name in ("gunicorn", "python", "uvicorn"):
        stub = stubs / name
        stub.write_text(f'#!/bin/sh\necho "{name} $*" >> "$CALLS"\n', encoding="utf-8", newline="\n")
        stub.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k != "MYREHAB_CONTAINER_STOP_GRACE"}
    env.update(PATH=f"{stubs.as_posix()}:/usr/bin:/bin", CALLS=(tmp_path / "calls").as_posix(),
               SERVICE_ROLE=role, SMS_ENABLED="false")
    if declared is not None:
        env["MYREHAB_CONTAINER_STOP_GRACE"] = declared
    result = subprocess.run([BASH, "start.sh"], cwd=REPO, env=env, capture_output=True, text=True, timeout=60)
    calls = (tmp_path / "calls").read_text(encoding="utf-8") if (tmp_path / "calls").exists() else ""
    return result, calls



import re as _re
from pathlib import Path as _Path

# THE BOUNDARY FROM ITS OWNER, never restated: start.sh's graceful timeout plus the 10 s margin
# its own FATAL check applies (owner decision 2026-10-13 moved it from 300 to 410 s).
_GRACEFUL = int(_re.search(r"^GRACEFUL_TIMEOUT_S=(\d+)", (_Path(__file__).resolve().parents[2] / "start.sh")
                           .read_text(encoding="utf-8"), _re.M).group(1))
_BOUNDARY = _GRACEFUL + 10
_M, _S = divmod(_BOUNDARY, 60)

@pytest.mark.parametrize("declared", [None, "40s", f"{_GRACEFUL}s", f"{_M}m{_S - 1}s" if _S else f"{_M - 1}m59s", "unparsable"])
def test_a_budget_shorter_than_the_drain_is_refused_before_migrating(tmp_path, declared):
    result, calls = _start(tmp_path, declared)
    assert result.returncode != 0, result.stdout
    assert "FATAL" in (result.stdout + result.stderr) and "stop" in (result.stdout + result.stderr)
    assert calls == "", f"start.sh ran {calls!r} before refusing"


@pytest.mark.parametrize("declared", [f"{_M}m{_S}s" if _S else f"{_M}m", f"{_BOUNDARY}s", str(_BOUNDARY), "10m"])
def test_a_budget_that_outlasts_the_drain_serves(tmp_path, declared):
    result, calls = _start(tmp_path, declared)
    assert result.returncode == 0, result.stdout + result.stderr
    gunicorn = [line for line in calls.splitlines() if line.startswith("gunicorn ")]
    assert len(gunicorn) == 1 and f"--graceful-timeout {_GRACEFUL}" in gunicorn[0], calls
