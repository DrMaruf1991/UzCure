"""The backend deploy builds only the commit it is labelled with, and accepts only the content it built.

Gate rows (tests/readiness/test_the_deploy_names_exactly_what_it_ships.py, strict xfails):
"the backend build passes the commit as --build-arg and never checks the source tree is clean
or matches it" and "the backend candidate is a mutable tag (myrehab-api:<12 chars of commit>);
no sha256 digest is recorded or verified anywhere in the deploy".

The real functions of deploy/hetzner/deploy/myrehab-deploy run in bash here; docker, compose,
the probe and the health wait are recorders. Real git repositories and a real attested
assembly (host-integration/final_manifest.py) are built in a temporary directory.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "deploy/hetzner/deploy/myrehab-deploy"
LIBRARY = SCRIPT.with_name("stop-budget.sh")
SOURCE_LINE = 'source "$INFRA/deploy/stop-budget.sh"'
BASH = "C:/Program Files/Git/bin/bash.exe" if os.name == "nt" else shutil.which("bash")
GIT = shutil.which("git")

pytestmark = pytest.mark.skipif(not (BASH and GIT), reason="needs bash and git")

FINAL_MANIFEST = '''import hashlib,json
from pathlib import Path
NAME='ASSEMBLED_FILES.json'
def files(root):
    return {p.relative_to(root).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob('*')) if p.is_file() and p != root/NAME}
def verify(root):
    root=Path(root);manifest=json.loads((root/NAME).read_text(encoding='utf-8'))
    if manifest['files']!=files(root):raise ValueError('Assembled file identity mismatch')
    return len(manifest['files'])
'''


def _definitions() -> str:
    text = SCRIPT.read_text(encoding="utf-8").replace("\r\n", "\n")
    return text.split("\ncase ${1:-} in\n", 1)[0].replace(SOURCE_LINE, f'source "{LIBRARY.as_posix()}"')


def _bash(tmp_path: Path, body: str, *args: str):
    file = tmp_path / "harness.sh"
    file.write_text(_definitions() + "\n" + body, encoding="utf-8", newline="\n")
    return subprocess.run([BASH, str(file), *args], capture_output=True, text=True)


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run([GIT, "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def checkout(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    _git(src, "init", "-q")
    _git(src, "config", "user.email", "t@example.test")
    _git(src, "config", "user.name", "t")
    _git(src, "config", "core.autocrlf", "false")
    (src / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8", newline="\n")
    _git(src, "add", "Dockerfile")
    _git(src, "commit", "-q", "-m", "one")
    return src, _git(src, "rev-parse", "HEAD")


def _verify(tmp_path, src: Path, commit: str):
    body = f'INFRA="{(REPO / "deploy/hetzner").as_posix()}"; verify_backend_source "$1" "$2" && echo VERIFIED'
    return _bash(tmp_path, body, src.as_posix(), commit)


def test_a_clean_checkout_at_its_commit_is_accepted(tmp_path, checkout):
    src, head = checkout
    result = _verify(tmp_path, src, head)
    assert result.returncode == 0 and "VERIFIED" in result.stdout, result.stderr


def test_a_checkout_at_another_commit_is_refused(tmp_path, checkout):
    src, head = checkout
    result = _verify(tmp_path, src, "1" * 40)
    assert result.returncode != 0 and "is not the requested" in result.stderr, result.stderr


@pytest.mark.parametrize("change", ["modified", "untracked"])
def test_a_dirty_checkout_is_refused(tmp_path, checkout, change):
    src, head = checkout
    if change == "modified":
        (src / "Dockerfile").write_text("FROM busybox\n", encoding="utf-8", newline="\n")
    else:
        (src / "stray.py").write_text("x = 1\n", encoding="utf-8")
    result = _verify(tmp_path, src, head)
    assert result.returncode != 0 and "dirty" in result.stderr, result.stderr


def _dangling(root: Path) -> None:
    (root / "app").mkdir(exist_ok=True)
    (root / "app/dangling.py").write_text("from app.gone import x\n", encoding="utf-8", newline="\n")


def _assemble(tmp_path, dangling=False):
    root = tmp_path / "asm"
    (root / "host-integration").mkdir(parents=True)
    (root / "host-integration/final_manifest.py").write_text(FINAL_MANIFEST, encoding="utf-8", newline="\n")
    (root / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8", newline="\n")
    if dangling:
        _dangling(root)
    host = "a" * 40
    (root / "ASSEMBLY.txt").write_text(f"host_repo_commit={host}\nv2_commit={'b' * 40}\n", encoding="utf-8",
                                       newline="\n")
    files = {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in sorted(root.rglob("*")) if p.is_file()}
    (root / "ASSEMBLED_FILES.json").write_text(json.dumps({"files": files}), encoding="utf-8")
    return root, host


@pytest.fixture
def assembly(tmp_path):
    return _assemble(tmp_path)


def test_an_assembly_with_an_unresolvable_import_is_refused(tmp_path):
    root, host = _assemble(tmp_path, dangling=True)
    result = _verify(tmp_path, root, host)
    assert result.returncode != 0, result.stdout
    assert "imports modules it does not contain" in result.stderr and "app.gone" in result.stderr, result.stderr


def test_a_checkout_with_an_unresolvable_import_is_refused(tmp_path, checkout):
    src, _ = checkout
    _dangling(src)
    _git(src, "add", "app/dangling.py")
    _git(src, "commit", "-q", "-m", "dangling")
    result = _verify(tmp_path, src, _git(src, "rev-parse", "HEAD"))
    assert result.returncode != 0, result.stdout
    assert "imports modules it does not contain" in result.stderr and "app.gone" in result.stderr, result.stderr


def test_an_attested_assembly_of_the_commit_is_accepted(tmp_path, assembly):
    root, host = assembly
    result = _verify(tmp_path, root, host)
    assert result.returncode == 0 and "VERIFIED" in result.stdout, result.stderr


def test_an_assembly_of_another_host_commit_is_refused(tmp_path, assembly):
    root, _ = assembly
    result = _verify(tmp_path, root, "c" * 40)
    assert result.returncode != 0 and "not built from host commit" in result.stderr, result.stderr


def test_an_assembly_changed_after_attestation_is_refused(tmp_path, assembly):
    root, host = assembly
    (root / "Dockerfile").write_text("FROM busybox\n", encoding="utf-8", newline="\n")
    result = _verify(tmp_path, root, host)
    assert result.returncode != 0 and "no longer matches" in result.stderr, result.stderr


def test_a_plain_directory_is_refused(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    result = _verify(tmp_path, plain, "a" * 40)
    assert result.returncode != 0 and "neither a git checkout nor an attested assembly" in result.stderr


ROLL_OUT = r'''
ROOT=$1; INFRA=$ROOT/infra; LOGFILE=$ROOT/deploy.log; RUNNING=$2; PY=$3
mkdir -p "$ROOT/env/staging" "$INFRA/compose"
printf 'API_IMAGE=old-api\nMOBILE_IMAGE=old-mobile\n' > "$ROOT/env/staging/stack.env"
# S1: every rollout first checks that both container env files declare the host's class.
case staging in prod) CLASS=production ;; *) CLASS=staging ;; esac
printf 'ENVIRONMENT=%s\nDEPLOYMENT_CLASS=%s\n' "$CLASS" "$CLASS" | tee "$ROOT/env/staging/app.env" > "$ROOT/env/staging/mobile.env"
docker() {
  printf 'docker %s\n' "$*" >> "$ROOT/calls"
  case "$1 $2" in
    "inspect -f") echo "$RUNNING" ;;
    "run --rm") printf 'exec gunicorn app.main:app \\\n  --graceful-timeout 300 \\\n' ;;
  esac
  return 0
}
compose() {
  printf 'compose %s\n' "$*" >> "$ROOT/calls"
  if [[ $2 == config ]]; then echo '{"services": {"api": {"stop_grace_period": "5m10s"}, "mobile": {}}}'; fi
  return 0
}
jq() { "$PY" -c 'import json,sys; print(json.load(sys.stdin)["services"]["api"]["stop_grace_period"])'; }
wait_healthy() { return 0; }
probe() { printf 200; }
roll_out staging myrehab-api:abc myrehab-api:abc abc "sha256:''' + "e" * 64 + r'''"
'''


@pytest.mark.parametrize("running,accepted", [("sha256:" + "e" * 64, True), ("sha256:" + "f" * 64, False)])
def test_the_rollout_is_accepted_only_if_the_api_runs_the_built_content(tmp_path, running, accepted):
    result = _bash(tmp_path, ROLL_OUT, tmp_path.as_posix(), running, Path(sys.executable).as_posix())
    log = (tmp_path / "deploy.log").read_text(encoding="utf-8") if (tmp_path / "deploy.log").exists() else ""
    stack = (tmp_path / "env/staging/stack.env").read_text(encoding="utf-8")
    if accepted:
        assert result.returncode == 0, result.stderr + result.stdout
        assert f"content=sha256:{'e' * 64}" in log, log
    else:
        assert result.returncode != 0, result.stdout
        assert "not the built" in result.stdout, result.stdout
        assert "FAILED" in log and "API_IMAGE=old-api" in stack, (log, stack)


def test_the_backend_verb_verifies_the_source_before_it_builds_and_pins_what_it_built():
    block = SCRIPT.read_text(encoding="utf-8").split("  backend)", 1)[1].split("  images)", 1)[0]
    verify, build = block.index('verify_backend_source "$src" "$commit"'), block.index("docker build")
    inspect, roll = block.index("docker image inspect --format '{{.Id}}'"), block.index("roll_out")
    assert verify < build < inspect < roll
    assert '"$id"' in block[roll:]
