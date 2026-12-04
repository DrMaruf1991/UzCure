"""Exercise the actual deploy shell with container calls replaced by a recorder."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "deploy/hetzner/deploy/myrehab-deploy"
LIBRARY = SCRIPT.with_name("stop-budget.sh")
SOURCE_LINE = 'source "$INFRA/deploy/stop-budget.sh"'
BASH = "C:/Program Files/Git/bin/bash.exe" if os.name == "nt" else shutil.which("bash")


@pytest.mark.parametrize("mode,env", [
    ("pre_fail", "staging"), ("post_fail", "staging"), ("ok", "staging"), ("ok", "prod"),
    # S1: a host whose container env files do not declare its class, or that run the
    # development label, is refused before any container call.
    ("no_class", "staging"), ("no_class", "prod"), ("dev_label", "staging"),
])
def test_registry_guard_controls_container_rollout(tmp_path, mode, env):
    assert BASH, "bash is required for the real deployment-script test"
    definitions = SCRIPT.read_text(encoding="utf-8").split("\ncase ${1:-} in\n", 1)[0]
    # The deployed script sources the one library from $INFRA; the test sources the tree's copy.
    definitions = definitions.replace(SOURCE_LINE, f'source "{LIBRARY.as_posix()}"')
    # Invoke real roll_out/set_images. No host paths, containers or networks used.
    harness = definitions + r'''
ROOT=$1; INFRA=$ROOT/infra; LOGFILE=$ROOT/deploy.log; MODE=$2; ENV=$3; PYTHON=$4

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
mkdir -p "$ROOT/env/$ENV" "$INFRA/deploy"
printf 'API_IMAGE=old-api\nMOBILE_IMAGE=old-mobile\n' > "$ROOT/env/$ENV/stack.env"
# S1: every rollout first checks that both container env files declare the host's class.
case $ENV in prod) CLASS=production ;; *) CLASS=$ENV ;; esac
case $MODE in
  no_class) printf 'ENVIRONMENT=%s\n' "$CLASS" ;;
  dev_label) printf 'ENVIRONMENT=development\nDEPLOYMENT_CLASS=%s\n' "$CLASS" ;;
  *) printf 'ENVIRONMENT=%s\nDEPLOYMENT_CLASS=%s\n' "$CLASS" "$CLASS" ;;
esac | tee "$ROOT/env/$ENV/app.env" > "$ROOT/env/$ENV/mobile.env"
: > "$ROOT/calls"
touch "$INFRA/deploy/check-canonical-registry.py"
docker() {
  printf 'docker %s\n' "$*" >> "$ROOT/calls"
  [[ $1 != ps ]] || return 0
  # The stop-budget guard reads the image's start.sh (test_deploy_refuses_a_stop_budget...).
  if [[ $1 == run && $* == *"--entrypoint cat"* ]]; then printf -- '--graceful-timeout 300\n'; return 0; fi
  if [[ $1 == exec && $MODE == post_fail ]]; then return 2; fi
  return 0
}
compose() {
  printf 'compose %s\n' "$*" >> "$ROOT/calls"
  if [[ $2 == config ]]; then printf '{"services":{"api":{"stop_grace_period":"5m10s"}}}'; return 0; fi
  if [[ $2 == run ]]; then
    grep -qx "API_IMAGE=old-api" "$ROOT/env/$ENV/stack.env" || return 3
    [[ $MODE != pre_fail ]] || return 2
  fi
  return 0
}
wait_healthy() { return 0; }
probe() { printf 200; }
roll_out "$ENV" new-api new-mobile test
'''
    file = tmp_path / "harness.sh"
    file.write_text(harness, encoding="utf-8", newline="\n")
    result = subprocess.run([BASH, str(file), tmp_path.as_posix(), mode, env, Path(sys.executable).as_posix()], capture_output=True, text=True)
    calls = (tmp_path / "calls").read_text(encoding="utf-8")
    stack = (tmp_path / "env" / env / "stack.env").read_text(encoding="utf-8")
    if mode in ("no_class", "dev_label"):
        assert result.returncode != 0, result.stdout
        assert calls == "", calls
        assert "API_IMAGE=old-api" in stack
        assert ("does not declare DEPLOYMENT_CLASS" if mode == "no_class" else "ENVIRONMENT=development") in result.stderr
    elif mode == "pre_fail":
        assert result.returncode != 0, result.stdout
        assert " up " not in calls, calls
        assert "API_IMAGE=old-api" in stack
        assert "existing containers unchanged" in result.stderr
    elif mode == "post_fail":
        assert result.returncode != 0
        assert "API_IMAGE=old-api" in stack
        # The rollback recreates both: the api through the stop budget (its replaced
        # container is drained in full), then mobile.
        rollback = calls[calls.index("docker exec"):]
        assert "up -d --no-deps --timeout 310 api" in rollback and "up -d --no-deps mobile" in rollback, calls
    else:
        assert result.returncode == 0, result.stderr
        assert "API_IMAGE=new-api" in stack
        if env == "staging":
            assert "--check-media" in calls
            assert calls.index(" run ") < calls.index(" up ")
            assert calls.count("docker exec") == 2
        else:
            assert "--check-media" not in calls
            assert "docker exec" not in calls
