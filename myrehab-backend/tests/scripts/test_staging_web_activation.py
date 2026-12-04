"""Run the actual deploy/rollback branches against isolated release files and HTTP.

Docker builds and Git/HTTP health metadata are fixtures. The shell control flow,
retention program, filesystem, symlinks and lazy HTTP reads are real. A stdlib
rsync recorder reproduces --delete semantics without requiring rsync in the
application image; the same failures are also reproduced with host rsync.
"""

import functools
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.request

import pytest

pytestmark = pytest.mark.skipif(os.name == "nt", reason="Linux release controller")
SOURCE = Path(__file__).resolve().parents[2] / "deploy/hetzner/deploy"


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if isinstance(content, bytes) else content.encode())
    return path


@pytest.fixture
def controller(tmp_path):
    root = tmp_path
    (root / "status").mkdir()
    library = root / "infra/deploy"
    library.mkdir(parents=True)
    shutil.copy2(SOURCE / "stop-budget.sh", library / "stop-budget.sh")
    shutil.copy2(SOURCE / "retain-web-static.py", library / "retain-actual.py")
    write(library / "retain-web-static.py", """import os, pathlib, runpy, sys
kind = 'validation.jsonl' if sys.argv[1] == '--validate-release' else 'retention.jsonl'
with pathlib.Path(os.environ['AUDIT_ROOT'], kind).open('a') as log:
    log.write(repr(sys.argv[1:])+'\\n')
runpy.run_path(str(pathlib.Path(__file__).with_name('retain-actual.py')), run_name='__main__')
""")
    source = (SOURCE / "myrehab-deploy").read_text()
    assert source.count("ROOT=/srv/myrehab") == 1
    deploy = write(root / "controller", source.replace("ROOT=/srv/myrehab", "ROOT=" + shlex.quote(str(root))))
    commands = root / "commands"
    commands.mkdir()
    python = "#!" + sys.executable + "\n"
    stubs = {
        "docker": "#!/bin/sh\nexit 0\n",
        "git": '#!/bin/sh\ncase "$3" in rev-parse) printf "%s\\n" "$AUDIT_COMMIT";; status|cat-file|merge-base) exit 0;; *) exit 97;; esac\n',
        "curl": python + "import os,pathlib\nprint((pathlib.Path(os.environ['AUDIT_BASE'])/'current/build.json').read_text())\n",
        "jq": python + """import json,sys,pathlib
args=[a for a in sys.argv[1:] if not a.startswith('-')]
data=json.loads(pathlib.Path(args[1]).read_text()) if len(args)>1 else json.load(sys.stdin)
value=data[args[0].removeprefix('.')]
print(value if isinstance(value,str) else json.dumps(value))
""",
        "rsync": python + """import json,os,pathlib,shutil,sys,urllib.request,urllib.error
assert sys.argv[1:3]==['-a','--delete']
source,target=map(pathlib.Path,sys.argv[-2:])
if target.exists(): shutil.rmtree(target)
shutil.copytree(source,target)
if os.environ.get('AUDIT_HTTP_URL'):
    try:
        with urllib.request.urlopen(os.environ['AUDIT_HTTP_URL']) as response: status=response.status
    except urllib.error.HTTPError as error: status=error.code
    pathlib.Path(os.environ['AUDIT_ROOT'],'during.json').write_text(json.dumps(status))
""",
    }
    for name, content in stubs.items():
        write(commands / name, content).chmod(0o755)
    write(root / "source/apps/web/package.json", "{}\n")

    def run(commit, *, env="staging", rollback=False, url=None):
        args = ["rollback", "web", env] if rollback else ["web", env, str(root / "source"), commit]
        settings = {**os.environ, "PATH": str(commands) + ":" + os.environ["PATH"],
                    "AUDIT_ROOT": str(root), "AUDIT_BASE": str(root / "web" / env), "AUDIT_COMMIT": commit}
        if url:
            settings["AUDIT_HTTP_URL"] = url
        return subprocess.run(["bash", str(deploy), *args], env=settings, capture_output=True, text=True)

    return root, run


def release(root, commit, assets, *, env="staging", active=False):
    base = root / "web" / env
    directory = base / "releases" / commit[:12]
    write(directory / "index.html", "published html")
    write(directory / "build.json", json.dumps({"commit": commit, "dirty": False}))
    for name, body in assets.items():
        write(directory / "_next/static" / name, body)
    if active:
        (base / "current").symlink_to("releases/" + commit[:12], target_is_directory=True)
    return directory


def build(root, commit, assets):
    out = root / "source/apps/web/out"
    if out.exists():
        shutil.rmtree(out)
    write(out / "index.html", "candidate html")
    write(out / "build.json", json.dumps({"commit": commit, "dirty": False}))
    for name, body in assets.items():
        write(out / "_next/static" / name, body)


@pytest.fixture
def lazy_url(controller):
    root, _ = controller
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(SimpleHTTPRequestHandler, directory=str(root / "web/staging/current")))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}/_next/static/chunks/lazy.js"
    server.shutdown()
    server.server_close()
    thread.join()


def fetch(url):
    try:
        with urllib.request.urlopen(url) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, b""


def test_forward_activation_preserves_old_tabs_before_and_after_switch(controller, lazy_url):
    root, run = controller
    a, b = "a" * 40, "b" * 40
    release(root, a, {"chunks/lazy.js": b"old bytes"}, active=True)
    build(root, b, {"chunks/new.js": b"new bytes"})
    assert fetch(lazy_url) == (200, b"old bytes")
    result = run(b, url=lazy_url)
    assert result.returncode == 0, result.stderr
    assert json.loads((root / "during.json").read_text()) == 200
    assert fetch(lazy_url) == (200, b"old bytes")
    assert (root / "web/staging/current/index.html").read_text() == "candidate html"
    assert not (root / "web/staging/pending" / b[:12]).exists()


def test_same_commit_deploy_never_mutates_the_served_release(controller, lazy_url):
    root, run = controller
    a = "a" * 40
    release(root, a, {"chunks/lazy.js": b"retained bytes"}, active=True)
    build(root, a, {"chunks/new.js": b"new build"})
    result = run(a, url=lazy_url)
    assert result.returncode == 0, result.stderr
    assert not (root / "during.json").exists(), "rsync must never write the active immutable release"
    assert fetch(lazy_url) == (200, b"retained bytes")


def test_failed_candidate_cannot_poison_the_next_valid_release(controller):
    root, run = controller
    a, b, c = "a" * 40, "b" * 40, "c" * 40
    release(root, a, {"chunks/stable.js": b"original"}, active=True)
    build(root, b, {"chunks/stable.js": b"collision"})
    failed = run(b)
    assert failed.returncode != 0 and "collision" in failed.stderr
    assert not (root / "web/staging/releases" / b[:12]).exists()
    assert (root / "web/staging/current").resolve().name == a[:12]
    build(root, c, {"chunks/stable.js": b"original"})
    valid = run(c)
    assert valid.returncode == 0, valid.stderr
    assert (root / "web/staging/current").resolve().name == c[:12]


def test_rollback_preserves_chunks_requested_by_tabs_from_the_newer_release(controller, lazy_url):
    root, run = controller
    a, b = "a" * 40, "b" * 40
    release(root, a, {"chunks/old.js": b"old"})
    release(root, b, {"chunks/lazy.js": b"newer bytes"}, active=True)
    write(root / "web/staging/previous", "releases/" + a[:12])
    assert fetch(lazy_url) == (200, b"newer bytes")
    result = run(a, rollback=True)
    assert result.returncode == 0, result.stderr
    assert (root / "web/staging/current").resolve().name == a[:12]
    assert fetch(lazy_url) == (200, b"newer bytes")


def test_production_branch_does_not_invoke_staging_retention(controller):
    root, run = controller
    a, b = "a" * 40, "b" * 40
    release(root, a, {"chunks/old.js": b"old"}, env="prod", active=True)
    build(root, b, {"chunks/new.js": b"new"})
    result = run(b, env="prod")
    assert result.returncode == 0, result.stderr
    assert not (root / "retention.jsonl").exists()
    assert not (root / "validation.jsonl").exists()


@pytest.mark.parametrize("previous", ["../prod/releases/aaaaaaaaaaaa", "releases/not-a-commit"])
def test_invalid_rollback_target_cannot_change_current(controller, lazy_url, previous):
    root, run = controller
    a = "a" * 40
    release(root, a, {"chunks/lazy.js": b"active bytes"}, active=True)
    write(root / "web/staging/previous", previous)
    result = run(a, rollback=True)
    assert result.returncode != 0
    assert (root / "web/staging/current").resolve().name == a[:12]
    assert fetch(lazy_url) == (200, b"active bytes")


def test_rollback_to_current_is_an_immutable_noop(controller, lazy_url):
    root, run = controller
    a = "a" * 40
    release(root, a, {"chunks/lazy.js": b"active bytes"}, active=True)
    write(root / "web/staging/previous", "releases/" + a[:12])
    result = run(a, rollback=True)
    assert result.returncode == 0, result.stderr
    assert not (root / "retention.jsonl").exists()
    assert (root / "validation.jsonl").read_text().count("--validate-release") == 1
    assert fetch(lazy_url) == (200, b"active bytes")


@pytest.mark.parametrize("same_current", [False, True])
def test_rollback_refuses_aliased_release_before_switch_or_noop(controller, lazy_url, same_current):
    root, run = controller
    a, b = "a" * 40, "b" * 40
    target = release(root, a, {"chunks/lazy.js": b"old bytes"}, active=same_current)
    if not same_current:
        release(root, b, {"chunks/lazy.js": b"old bytes", "chunks/new.js": b"new immutable bytes"}, active=True)
    outside = root / "outside"
    target.rename(outside)
    target.symlink_to(outside, target_is_directory=True)
    write(root / "web/staging/previous", "releases/" + a[:12])
    before = os.readlink(root / "web/staging/current")
    result = run(a, rollback=True)
    assert result.returncode != 0
    assert os.readlink(root / "web/staging/current") == before
    assert fetch(lazy_url) == (200, b"old bytes")
    assert not (outside / "_next/static/chunks/new.js").exists()


def test_forward_refuses_aliased_staging_base_before_writing_candidate(controller):
    root, run = controller
    a, b = "a" * 40, "b" * 40
    release(root, a, {"chunks/old.js": b"old"}, active=True)
    build(root, b, {"chunks/new.js": b"new"})
    base = root / "web/staging"
    outside = root / "outside"
    base.rename(outside)
    base.symlink_to(outside, target_is_directory=True)
    result = run(b)
    assert result.returncode != 0
    assert not (outside / "pending" / b[:12]).exists()
    assert not (outside / "releases" / b[:12]).exists()


def test_dirty_current_artifact_is_not_reported_as_an_idempotent_success(controller, lazy_url):
    root, run = controller
    a = "a" * 40
    active = release(root, a, {"chunks/lazy.js": b"active bytes"}, active=True)
    write(active / "build.json", json.dumps({"commit": a, "dirty": True}))
    build(root, a, {"chunks/new.js": b"new build"})
    result = run(a, url=lazy_url)
    assert result.returncode != 0
    assert not (root / "during.json").exists()
    assert fetch(lazy_url) == (200, b"active bytes")
