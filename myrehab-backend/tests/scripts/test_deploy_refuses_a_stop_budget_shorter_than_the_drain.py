"""The real deploy shell refuses an api stop budget the image's drain would outlive (RC-027).

The compose file under /srv/myrehab/infra is rsynced on its own; start.sh ships inside
the image. Measured live 2026-10-08: staging ran stop_grace_period 40 s against an
image whose gunicorn --graceful-timeout is 300 s, so a deploy SIGKILLs running plan
generations mid provider call. `roll_out` must refuse that pairing before backup,
image switch or any container change, and must still roll out a consistent pairing.

The actual roll_out/check_stop_budget run in bash; docker and compose are recorders
answering with a fake effective compose config and a fake image start.sh. No host
path, container or network is used.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "deploy/hetzner/deploy/myrehab-deploy"
LIBRARY = SCRIPT.with_name("stop-budget.sh")
SOURCE_LINE = 'source "$INFRA/deploy/stop-budget.sh"'
BASH = "C:/Program Files/Git/bin/bash.exe" if os.name == "nt" else shutil.which("bash")


def _run(tmp_path: Path, *, stop_grace, graceful: int | None, env: str = "staging", probe_code: int = 200):
    assert BASH, "bash is required for the real deployment-script test"
    definitions = SCRIPT.read_text(encoding="utf-8").split("\ncase ${1:-} in\n", 1)[0]
    # The deployed script sources the one library from $INFRA; the test sources the tree's copy.
    definitions = definitions.replace(SOURCE_LINE, f'source "{LIBRARY.as_posix()}"')
    config = json.dumps({"services": {"api": {"stop_grace_period": stop_grace}, "mobile": {}}})
    start_sh = (
        "exec gunicorn app.main:app \\\n"
        + (f"        --graceful-timeout {graceful} \\\n" if graceful is not None else "")
        + '        --forwarded-allow-ips "*"\n'
    )
    (tmp_path / "config.json").write_text(config, encoding="utf-8", newline="\n")
    (tmp_path / "start.sh").write_text(start_sh, encoding="utf-8", newline="\n")
    harness = definitions + r'''
ROOT=$1; INFRA=$ROOT/infra; LOGFILE=$ROOT/deploy.log; ENV=$2; PYTHON=$3; PROBE=$4

# jq stand-in for the guard's one filter, so the test needs no jq binary. The real
# filter was measured with jq 1.8.1 on the deploy host:
#   jq -r --arg s api '.services[$s].stop_grace_period'  ->  5m10s | 40s | null
jq() {
  local raw=0 name="" value="" filter=""
  while (( $# )); do
    case $1 in -r) raw=1 ;; --arg) name=$2; value=$3; shift 2 ;; *) filter=$1 ;; esac
    shift
  done
  (( raw )) || return 9
  "$PYTHON" -c 'import json,sys
v=json.load(sys.stdin); f, name, value = sys.argv[1:4]
f = f.replace("[$" + name + "]", "." + value) if name else f
for k in f.strip(".").split("."): v = v.get(k) if isinstance(v, dict) else None
print("null" if v is None else v)' "$filter" "$name" "$value"
}
mkdir -p "$ROOT/env/$ENV" "$INFRA/compose"
printf 'API_IMAGE=old-api\nMOBILE_IMAGE=old-mobile\n' > "$ROOT/env/$ENV/stack.env"
# S1: every rollout first checks that both container env files declare the host's class.
case $ENV in prod) CLASS=production ;; *) CLASS=$ENV ;; esac
printf 'ENVIRONMENT=%s\nDEPLOYMENT_CLASS=%s\n' "$CLASS" "$CLASS" | tee "$ROOT/env/$ENV/app.env" > "$ROOT/env/$ENV/mobile.env"
docker() {
  printf 'docker %s\n' "$*" >> "$ROOT/calls"
  case $1 in
    ps) return 0 ;;
    run) cat "$ROOT/start.sh" ;;
  esac
  return 0
}
compose() {
  printf 'compose %s\n' "$*" >> "$ROOT/calls"
  if [[ $2 == config ]]; then cat "$ROOT/config.json"; fi
  return 0
}
wait_healthy() { return 0; }
probe() { printf "$PROBE"; }
roll_out "$ENV" new-api new-mobile test
'''
    file = tmp_path / "harness.sh"
    file.write_text(harness, encoding="utf-8", newline="\n")
    result = subprocess.run([BASH, str(file), tmp_path.as_posix(), env, Path(sys.executable).as_posix(), str(probe_code)], capture_output=True, text=True)
    calls = (tmp_path / "calls").read_text(encoding="utf-8")
    stack = (tmp_path / "env" / env / "stack.env").read_text(encoding="utf-8")
    return result, calls, stack


def _refused(result, calls, stack):
    assert result.returncode != 0, result.stdout
    assert "existing containers unchanged" in result.stderr, result.stderr
    assert " up " not in calls, calls
    assert "API_IMAGE=old-api" in stack
    assert "myrehab-backup" not in calls


@pytest.mark.parametrize("env", ["staging", "prod"])
def test_the_measured_staging_pairing_is_refused_before_anything_changes(tmp_path, env):
    # Live staging 2026-10-08: StopTimeout 40, start.sh --graceful-timeout 300.
    result, calls, stack = _run(tmp_path, stop_grace="40s", graceful=300, env=env)
    _refused(result, calls, stack)
    assert "SIGKILL running plan generations" in result.stderr


def test_an_unset_stop_grace_is_dockers_ten_seconds_and_refused(tmp_path):
    result, calls, stack = _run(tmp_path, stop_grace=None, graceful=300)
    _refused(result, calls, stack)


def test_an_image_without_a_graceful_timeout_is_refused(tmp_path):
    result, calls, stack = _run(tmp_path, stop_grace="5m10s", graceful=None)
    _refused(result, calls, stack)
    assert "names no gunicorn --graceful-timeout" in result.stderr


def test_an_unreadable_stop_grace_is_refused(tmp_path):
    result, calls, stack = _run(tmp_path, stop_grace="500ms", graceful=300)
    _refused(result, calls, stack)


@pytest.mark.parametrize("stop_grace,graceful", [("5m10s", 300), ("40s", 30)])
def test_a_budget_that_outlasts_the_image_drain_rolls_out(tmp_path, stop_grace, graceful):
    # 5m10s/300: the tracked definitions. 40s/30: an older image with a 30 s graceful
    # timeout is consistent with a 40 s grace (whether 30 s covers that image's own
    # drain is that image's own start.sh test).
    result, calls, stack = _run(tmp_path, stop_grace=stop_grace, graceful=graceful)
    assert result.returncode == 0, result.stderr
    assert "API_IMAGE=new-api" in stack
    assert calls.index("config --format json") < calls.index(" up ")
    assert "docker run --rm --network none --entrypoint cat new-api start.sh" in calls
    # The replaced container is stopped with the budget, not its own old StopTimeout
    # (compose recreate otherwise uses the old container's: measured 3.2 s for 3 s -> 20 s).
    budget = 310 if stop_grace == "5m10s" else 40
    assert f"up -d --no-deps --timeout {budget} api" in calls, calls


def test_the_deploy_script_sources_the_one_library_exactly_once():
    assert SCRIPT.read_text(encoding="utf-8").count(SOURCE_LINE) == 1


def test_a_failed_rollout_rolls_back_with_the_budget_too(tmp_path):
    # The api never answers through nginx: roll_out restores the previous images and
    # recreates the api again; that recreate also drains the replaced container in full.
    result, calls, stack = _run(tmp_path, stop_grace="5m10s", graceful=300, probe_code=500)
    assert result.returncode != 0 and "API_IMAGE=old-api" in stack
    ups = [line for line in calls.splitlines() if " up " in line and " api" in line]
    assert len(ups) == 2 and all("--timeout 310 api" in line for line in ups), calls
    assert "docker run --rm --network none --entrypoint cat old-api start.sh" in calls
