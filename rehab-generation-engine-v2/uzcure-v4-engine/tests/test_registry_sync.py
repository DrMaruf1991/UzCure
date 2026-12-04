"""scripts/sync_production_registry.py, driven as a real process.

Nothing here reaches a real container, database or network beyond 127.0.0.1:
- `docker` is a fake executable placed first on PATH. `docker exec -i <backend> python -` really executes the code
  the script pipes in, against stub `sqlalchemy` / `app.*` modules, so the script's own backend snippets run.
- the engine is a local HTTP server that reads the published file on reload, like the real one.
- on Windows only, a test-local `fcntl` module (msvcrt byte lock) satisfies the script's `import fcntl`; the script's
  production lock code is not changed and on Linux the real fcntl is used.

Every row below is a synthetic fixture; no value is a clinical statement.
Set UZCURE_SYNC_SCRIPT_UNDER_TEST to run the same scenarios against another copy of the script.
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
SCRIPT = Path(os.environ.get("UZCURE_SYNC_SCRIPT_UNDER_TEST") or REPO / "scripts" / "sync_production_registry.py")
BACKEND, ENGINE = "myrehab-prod-api-1", "uzcure-v4-prod-api"
TOKEN = "test-token-SECRET-5f1c"
EXIT_FAILED, EXIT_UNCONFIRMED = 1, 3

FAKE_DOCKER = r'''
import json, os, sys, time
D = os.environ["FAKE_DOCKER_STATE"]
def state():
    with open(os.path.join(D, "state.json"), encoding="utf-8") as f:
        return json.load(f)
def log(entry):
    with open(os.path.join(D, "docker.log"), "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")
def bump(name):
    path = os.path.join(D, "count-" + name)
    n = (int(open(path).read()) if os.path.exists(path) else 0) + 1
    with open(path, "w") as f:
        f.write(str(n))
    return n
argv, st = sys.argv[1:], state()
if argv[:1] == ["inspect"]:
    log({"cmd": "inspect", "container": argv[1]})
    if argv[1] != "uzcure-v4-prod-api":
        sys.exit(1)
    sys.stdout.write(json.dumps(st["mounts"]))
    sys.exit(0)
if argv[:2] == ["exec", "-i"] and argv[3:] == ["python", "-"]:
    code = sys.stdin.buffer.read().decode("utf-8")
    kind = "export" if "exercise_library" in code else "reload" if "reload-registry" in code else "meta"
    n = bump("docker-" + kind)
    log({"cmd": "exec", "container": argv[2], "kind": kind})
    if argv[2] != "myrehab-prod-api-1":
        sys.exit(125)
    hang = (st.get("hang") or {}).get(kind, {}).get(str(n))
    if hang:                      # docker exec itself never returns in time
        time.sleep(hang)
        sys.exit(1)
    sys.stdout.reconfigure(encoding="utf-8")   # a container prints UTF-8 whatever the host locale is
    if st.get("stdout_noise"):
        print(st["stdout_noise"])
    sys.path.insert(0, os.path.join(D, "stubs"))
    exec(compile(code, "<backend>", "exec"), {"__name__": "__main__"})
    sys.stdout.flush()
    sys.exit(0)
sys.exit(64)
'''

STUBS = {
    "sqlalchemy/__init__.py": "def text(sql):\n    return sql\n",
    "app/__init__.py": "",
    "app/db/__init__.py": "",
    "app/db/database.py": r'''
import json, os
D = os.environ["FAKE_DOCKER_STATE"]
def _log(sql):
    with open(os.path.join(D, "sql.log"), "a", encoding="utf-8") as f:
        f.write(json.dumps(sql) + "\n")
class _Session:
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False
    def execute(self, sql):
        _log(sql)
        if "exercise_library" not in sql:
            return []
        path = os.path.join(D, "count-export")
        n = (int(open(path).read()) if os.path.exists(path) else 0) + 1
        with open(path, "w") as f:
            f.write(str(n))
        with open(os.path.join(D, "state.json"), encoding="utf-8") as f:
            sequence = json.load(f)["db_sequence"]
        with open(os.path.join(D, sequence[min(n, len(sequence)) - 1]), encoding="utf-8") as f:
            return [(json.dumps(row, ensure_ascii=False),) for row in json.load(f)]
    def rollback(self):
        _log("ROLLBACK")
def SessionLocal():
    return _Session()
''',
    "app/services/__init__.py": "",
    "app/services/registry_dose_review_export.py": r'''
import json
from sqlalchemy import text
SNAPSHOT_SQL = "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
def export_canonical_rows(db, export_sql):
    db.execute(text(SNAPSHOT_SQL))
    return [json.loads(row[0]) for row in db.execute(text(export_sql))]
''',
    "app/features/__init__.py": "",
    "app/features/plan_generation/__init__.py": "",
    "app/features/plan_generation/settings.py": r'''
import json, os
class _Settings:
    def __init__(self):
        with open(os.path.join(os.environ["FAKE_DOCKER_STATE"], "state.json"), encoding="utf-8") as f:
            st = json.load(f)
        self.UZCURE_V4_URL, self.UZCURE_V4_TOKEN = st["engine_url"], st["engine_token"]
def get_plan_v2_settings():
    return _Settings()
''',
}

FCNTL_SHIM = r'''"""Test-only stand-in for Linux fcntl on Windows: a real exclusive lock via msvcrt."""
import msvcrt
LOCK_SH, LOCK_EX, LOCK_NB, LOCK_UN = 1, 2, 4, 8
def flock(file, operation):
    fd = file if isinstance(file, int) else file.fileno()
    if operation & LOCK_UN:
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        return
    try:
        msvcrt.locking(fd, msvcrt.LK_NBLCK if operation & LOCK_NB else msvcrt.LK_LOCK, 1)
    except OSError as error:
        raise BlockingIOError(error.errno, "lock is held") from error
'''


def row(n: int, **over) -> dict:
    base = {
        "exercise_id": f"EX_{n:03d}", "canonical_name": f"Fixture exercise {n}", "display_name": {"en": f"Fixture {n}"},
        "aliases": [], "specialty": "fixture", "body_region": "knee", "category": "strength", "subcategory": None,
        "allowed_phases": ["early"], "applicable_conditions": ["fixture_condition"],
        "contraindications": ["fixture contraindication"], "precautions": ["fixture precaution"],
        "safety_level": "standard", "default_sets": "3", "default_reps": "10", "default_hold": "5",
        "default_frequency": "daily", "dosage_ranges": {"sets_min": 1, "sets_max": 3}, "equipment_needed": [],
        "supervision_level": "independent", "instructions": {"en": "Fixture instruction."}, "video_url": None,
        "amount_requirement": None,
    }
    base.update(over)
    return base


def canonical_payload(rows: list[dict]) -> str:
    return "\n".join(json.dumps(r, sort_keys=True, ensure_ascii=False) for r in sorted(rows, key=lambda r: r["exercise_id"]))


def digest(rows: list[dict]) -> str:
    return hashlib.sha256(canonical_payload(rows).encode("utf-8")).hexdigest()


def canonical_bytes(rows: list[dict]) -> bytes:
    return (canonical_payload(rows) + "\n").encode("utf-8")


def legacy_bytes(rows: list[dict]) -> bytes:
    """A file this script did not write: other row order, key order and escaping. Rollback must restore these bytes."""
    return ("\n".join(json.dumps(dict(reversed(list(r.items())))) for r in reversed(rows)) + "\n\n").encode("ascii")


def read_rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as source:
        return [json.loads(line) for line in source if line.strip()]


class FakeEngine:
    """Serves /v1/meta and /v1/admin/reload-registry like api.py: reload reads the bound file, then swaps."""

    def __init__(self, registry_file: Path, rows: list[dict]) -> None:
        self.registry_file, self.live_rows, self.vectors_ready = registry_file, rows, True
        self.configured_file = "/registry/exercises.jsonl"
        self.registry_source = "file"
        self.enrichment_contract = None
        self.enrichment_bad_count = False
        self.enrichment_invalid = False
        self.plan: list = []          # behaviour of each next reload; default "ok"
        self.on_reload = None
        self.requests: list[tuple[str, str]] = []
        self.unauthorized = 0
        self.reload_lock = threading.Lock()
        engine = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, status, body):
                data = json.dumps(body).encode()
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:
                    pass                      # the client gave up (timeout scenarios)

            def _handle(self, method):
                engine.requests.append((method, self.path))
                if self.headers.get("Authorization") != "Bearer " + TOKEN:
                    engine.unauthorized += 1
                    return self._send(401, {"error": "unauthorized"})
                if method == "GET" and self.path == "/v1/meta":
                    return self._send(200, {"registry": engine.status(),
                                            "settings": {"registry_source": engine.registry_source, "registry_file": engine.configured_file}})
                if method == "POST" and self.path == "/v1/admin/reload-registry":
                    return self._send(*engine.reload())
                return self._send(404, {"error": "not found"})

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

        class Server(ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, request, client_address):
                pass

        self.server = Server(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def status(self) -> dict:
        status = {"rows": len(self.live_rows), "content_hash": digest(self.live_rows)[:16],
                  "vectors_ready": self.vectors_ready, "condition_codes": 0}
        if self.enrichment_contract is not None:
            count = sum('source_enrichment' in row for row in self.live_rows)
            status['source_enrichment'] = {
                'contract': self.enrichment_contract,
                'unreviewed_rows': count + int(bool(count) and self.enrichment_bad_count),
                'invalid_rows': int(bool(count) and self.enrichment_invalid),
            }
        return status

    def reload(self):
        behaviour = self.plan.pop(0) if self.plan else "ok"
        if self.on_reload:
            self.on_reload()
        if behaviour == "http500":
            return 500, {"error": "embedding provider unavailable"}
        if not self.reload_lock.acquire(blocking=False):
            return 400, {"error": "a registry reload is already running"}
        try:
            try:
                rows = read_rows(self.registry_file)
            except (OSError, ValueError):
                return 500, {"error": "registry unreadable"}
            if isinstance(behaviour, tuple) and behaviour[0] == "slow":
                time.sleep(behaviour[1])
            self.live_rows, self.vectors_ready = rows, behaviour != "novec"
            return 200, self.status()
        finally:
            self.reload_lock.release()

    def posts(self) -> int:
        return sum(1 for method, _ in self.requests if method == "POST")

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class World:
    def __init__(self, case, live_rows, db_versions, file_bytes="legacy"):
        self.case = case
        self.root = Path(tempfile.mkdtemp(prefix="regsync-"))
        case.addCleanup(shutil.rmtree, self.root, True)
        self.directory, self.state_dir = self.root / "registry", self.root / "state"
        self.directory.mkdir()
        self.state_dir.mkdir()
        self.file, self.previous = self.directory / "exercises.jsonl", self.directory / "exercises.jsonl.previous"
        self.manifest = self.root / "registry-sync-approval.json"
        self.old_bytes = legacy_bytes(live_rows) if file_bytes == "legacy" else file_bytes
        if self.old_bytes is not None:
            self.file.write_bytes(self.old_bytes)
        self.live_rows = live_rows
        self.engine = FakeEngine(self.file, live_rows)
        case.addCleanup(self.engine.close)
        for name, source in STUBS.items():
            target = self.state_dir / "stubs" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(source, encoding="utf-8")
        self.state = {"mounts": [{"Type": "bind", "Source": str(self.directory), "Destination": "/registry", "RW": False}],
                      "engine_url": self.engine.url, "engine_token": TOKEN, "db_sequence": []}
        self.set_db(*db_versions)

    def save(self) -> None:
        (self.state_dir / "state.json").write_text(json.dumps(self.state), encoding="utf-8")

    def set_db(self, *versions) -> None:
        """Each export returns the next version; the last one repeats."""
        self.state["db_sequence"] = []
        for index, rows in enumerate(versions):
            (self.state_dir / f"db-{index}.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
            self.state["db_sequence"].append(f"db-{index}.json")
        self.save()

    def command(self, *args) -> list[str]:
        return [sys.executable, "-B", str(SCRIPT), "--directory", str(self.directory), "--manifest", str(self.manifest),
                "--reload-timeout", "30", "--rollback-attempts", "10", "--rollback-wait", "0.4", *args]

    def environment(self) -> dict:
        env = os.environ.copy()
        env["PATH"] = str(self.case.bin_dir) + os.pathsep + env.get("PATH", "")
        env["FAKE_DOCKER_STATE"] = str(self.state_dir)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        if os.name == "nt":
            env["PYTHONPATH"] = str(self.case.shim_dir) + os.pathsep + env.get("PYTHONPATH", "")
        return env

    def start(self, *args) -> subprocess.Popen:
        return subprocess.Popen(self.command(*args), env=self.environment(), cwd=self.root, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8")

    def run(self, *args) -> "Result":
        process = self.start(*args)
        out, err = process.communicate(timeout=180)
        return self.result(process.returncode, out, err)

    def result(self, code, out, err) -> "Result":
        self.case.assertNotIn(TOKEN, out + err, "the engine token leaked into script output")
        self.case.assertEqual(self.engine.unauthorized, 0)
        return Result(code, out, err)

    def tree(self) -> dict:
        return {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in sorted(self.directory.iterdir())}

    def log(self, name) -> list:
        path = self.state_dir / name
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def approve(self, gated_sha256, **extra) -> None:
        self.manifest.write_text(json.dumps({"approved_gated_diff_sha256": gated_sha256, "reviewed_by": "Fixture Reviewer",
                                             "reviewed_at": "2026-11-29", **extra}), encoding="utf-8")

    def leftovers(self) -> list[str]:
        return sorted(p.name for p in self.directory.iterdir() if p.name.startswith(".export-"))


class Result:
    def __init__(self, code, out, err):
        self.code, self.out, self.err = code, out, err

    def _last_json(self, text):
        lines = [line for line in text.splitlines() if line.strip().startswith("{")]
        return json.loads(lines[-1]) if lines else None

    @property
    def report(self):
        return self._last_json(self.out)

    @property
    def error(self):
        return self._last_json(self.err)

    def __repr__(self):
        return f"exit={self.code}\nstdout={self.out}\nstderr={self.err}"


OLD = [row(1), row(2), row(3)]
UNGATED = [row(1, video_url="https://example.invalid/1.mp4"), row(2), row(3), row(4)]      # edit + addition only
SHRUNK = [row(1)]
SAFETY_NULLED = [row(1, contraindications=None), row(2), row(3)]
DOSE_CHANGED = [row(1), row(2, dosage_ranges={"sets_min": 2, "sets_max": 5}), row(3)]


class SyncProcessCase(unittest.TestCase):
    bin_dir: Path
    shim_dir: Path

    @classmethod
    def setUpClass(cls):
        cls.tools = Path(tempfile.mkdtemp(prefix="regsync-tools-"))
        cls.addClassCleanup(shutil.rmtree, cls.tools, True)
        cls.bin_dir, cls.shim_dir = cls.tools / "bin", cls.tools / "shim"
        cls.bin_dir.mkdir()
        cls.shim_dir.mkdir()
        if os.name == "nt":
            # CreateProcess only finds `docker` as docker.exe: use pip's console-script launcher with the fake
            # program appended as a zip, exactly how pip builds its own .exe entry points.
            try:
                import pip._vendor.distlib as distlib
            except ImportError:
                raise unittest.SkipTest("pip's launcher stub is needed to build a fake docker.exe on Windows")
            stub = "t64-arm.exe" if platform.machine().lower() in ("arm64", "aarch64") else "t64.exe"
            archive = io.BytesIO()
            with zipfile.ZipFile(archive, "w") as z:
                z.writestr("__main__.py", FAKE_DOCKER)
            (cls.bin_dir / "docker.exe").write_bytes((Path(distlib.__file__).parent / stub).read_bytes()
                                                     + f'#!"{sys.executable}"\r\n'.encode() + archive.getvalue())
            (cls.shim_dir / "fcntl.py").write_text(FCNTL_SHIM, encoding="utf-8")
        else:
            fake = cls.bin_dir / "docker"
            fake.write_text(f"#!{sys.executable}\n{FAKE_DOCKER}", encoding="utf-8")
            fake.chmod(0o755)

    def assert_rolled_back(self, world, result, stage):
        """Old bytes back on disk, engine verified on the old registry, and the message says so."""
        self.assertEqual(result.code, EXIT_FAILED, result)
        self.assertEqual(world.file.read_bytes(), world.old_bytes, "previous registry file was not restored")
        self.assertEqual(world.engine.status()["content_hash"], digest(world.live_rows)[:16])
        self.assertTrue(world.engine.status()["vectors_ready"])
        error = result.error
        self.assertIsNotNone(error, result)
        self.assertEqual(error["stage"], stage, result)
        self.assertIs(error["rolled_back"], True)
        self.assertIs(error["published"], False)
        self.assertEqual(error["previous_sha256"], digest(world.live_rows))
        self.assertNotIn("no registry published", result.err)
        self.assertEqual(world.leftovers(), [])


class PublishAndRollback(SyncProcessCase):
    def test_ungated_change_is_published_backed_up_and_verified(self):
        world = World(self, OLD, [UNGATED])
        (world.directory / ".export-left-by-a-killed-run").write_bytes(b"partial")
        result = world.run()
        self.assertEqual(result.code, 0, result)
        self.assertEqual(world.file.read_bytes(), canonical_bytes(UNGATED))
        self.assertEqual(world.previous.read_bytes(), world.old_bytes, "previous file must be kept byte for byte")
        self.assertEqual(world.engine.status()["content_hash"], digest(UNGATED)[:16])
        report = result.report
        self.assertEqual((report["rows"], report["sha256"], report["changed"]), (4, digest(UNGATED), True))
        self.assertEqual(report["previous_sha256"], digest(OLD))
        self.assertEqual(report["gate"]["status"], "not_required")
        self.assertEqual((report["diff"]["added"], report["diff"]["removed"]), (1, 0))
        self.assertEqual(world.leftovers(), [])
        self.assertFalse(world.manifest.exists(), "the script must never write an approval")

    def test_export_runs_read_only_and_rolls_back_its_transaction(self):
        world = World(self, OLD, [UNGATED])
        self.assertEqual(world.run().code, 0)
        sql = world.log("sql.log")
        self.assertEqual(sql[0], "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        self.assertIn("exercise_library", sql[1])
        self.assertEqual(sql[2], "ROLLBACK")
        self.assertTrue(
            all(s == "ROLLBACK" or s.startswith(("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY", "SELECT")) for s in sql),
            sql,
        )

    def test_missing_receipt_export_helper_fails_export_closed(self):
        world = World(self, OLD, [UNGATED])
        (world.state_dir / "stubs" / "app" / "services" / "registry_dose_review_export.py").unlink()
        result = world.run()
        self.assertEqual(result.code, EXIT_FAILED, result)
        self.assertEqual(result.error["stage"], "export", result)
        self.assertIs(result.error["published"], False)
        self.assertEqual(world.file.read_bytes(), world.old_bytes)
        self.assertEqual(world.engine.posts(), 0)

    def test_nothing_to_do_writes_nothing_and_does_not_reload(self):
        world = World(self, OLD, [OLD], file_bytes=canonical_bytes(OLD))
        before = world.tree()
        result = world.run()
        self.assertEqual(result.code, 0, result)
        after = world.tree()
        after.pop(".sync.lock", None)
        self.assertEqual(after, before)
        self.assertEqual(world.engine.posts(), 0)
        self.assertIs(result.report["changed"], False)

    def test_reload_http_failure_restores_previous_file_and_confirms_old_live_hash(self):
        world = World(self, OLD, [UNGATED])
        world.engine.plan = ["http500"]
        result = world.run()
        self.assert_rolled_back(world, result, "reload")
        self.assertIn("engine-http-500", result.error["error"])
        self.assertGreaterEqual(world.engine.posts(), 2, "rollback must reload the restored file")

    def test_docker_exec_timeout_during_reload_rolls_back(self):
        world = World(self, OLD, [UNGATED])
        world.state["hang"] = {"reload": {"1": 8}}
        world.save()
        result = world.run("--reload-timeout", "3")
        self.assert_rolled_back(world, result, "reload")
        self.assertIn("timeout", result.error["error"])

    def test_reload_that_finishes_after_the_timeout_is_still_rolled_back(self):
        """The engine keeps loading the new file after the client gave up, and refuses a second reload meanwhile."""
        world = World(self, OLD, [UNGATED])
        world.engine.plan = [("slow", 5.0)]
        result = world.run("--reload-timeout", "3")
        self.assert_rolled_back(world, result, "reload")
        self.assertGreaterEqual(world.engine.posts(), 3, "the busy engine must be retried until the rollback loads")

    def test_reload_without_search_index_is_rolled_back(self):
        world = World(self, OLD, [UNGATED])
        world.engine.plan = ["novec"]
        result = world.run()
        self.assert_rolled_back(world, result, "verify")

    def test_unconfirmed_rollback_is_an_explicit_distinct_failure(self):
        world = World(self, OLD, [UNGATED])
        world.engine.plan = ["http500"] * 50
        result = world.run("--rollback-attempts", "3", "--rollback-wait", "0.1")
        self.assertEqual(result.code, EXIT_UNCONFIRMED, result)
        error = result.error
        self.assertEqual(error["stage"], "rollback-unconfirmed")
        self.assertEqual(error["rolled_back"], "unconfirmed")
        self.assertIs(error["file_restored"], True)
        self.assertEqual(world.file.read_bytes(), world.old_bytes)
        self.assertIn("could not be confirmed", error["error"])
        self.assertEqual(world.engine.posts(), 1 + 3)

    def test_lost_backup_means_rollback_failure_names_the_file_left_on_disk(self):
        world = World(self, OLD, [UNGATED])
        world.engine.plan = ["http500"]
        world.engine.on_reload = lambda: world.previous.unlink(missing_ok=True)
        result = world.run()
        self.assertEqual(result.code, EXIT_UNCONFIRMED, result)
        error = result.error
        self.assertEqual(error["stage"], "rollback-restore")
        self.assertIs(error["rolled_back"], False)
        self.assertIs(error["published"], True)
        self.assertEqual(world.file.read_bytes(), canonical_bytes(UNGATED))
        self.assertEqual(error["file_sha256"], digest(UNGATED))
        self.assertEqual(world.engine.status()["content_hash"], digest(OLD)[:16])

    def test_non_ascii_rows_and_backend_stdout_noise(self):
        cyrillic = [row(1, instructions={"ru": "Медленно согните колено", "uz-Cyrl": "Тиззани секин букинг"}), row(2)]
        world = World(self, [row(1), row(2)], [cyrillic])
        world.state["stdout_noise"] = "WARNING: something printed at import"
        world.save()
        result = world.run()
        self.assertEqual(result.code, 0, result)
        self.assertEqual(world.file.read_bytes(), canonical_bytes(cyrillic))
        self.assertIn("Медленно".encode("utf-8"), world.file.read_bytes())
        self.assertEqual(result.report["sha256"], digest(cyrillic))


class PublicationGate(SyncProcessCase):
    def test_enrichment_publication_requires_engine_capability(self):
        enriched = [row(1, source_enrichment={'fixture': 'unreviewed'}), row(2), row(3)]
        world = World(self, OLD, [enriched])
        check = world.run('--check', '--detail')
        world.approve(check.report['gate']['gated_diff_sha256'])
        result = world.run()
        self.assertEqual(result.code, EXIT_FAILED, result)
        self.assertEqual(result.error['stage'], 'precondition')
        self.assertEqual(world.file.read_bytes(), world.old_bytes)
        self.assertEqual(world.engine.posts(), 0)

    def test_enrichment_is_safety_gated_and_verified_after_reload(self):
        enriched = [row(1, source_enrichment={'fixture': 'unreviewed'}), row(2), row(3)]
        world = World(self, OLD, [enriched])
        world.engine.enrichment_contract = 'registry-source-enrichment-export/1'
        check = world.run('--check', '--detail')
        self.assertIn('source_enrichment', check.report['gated_diff']['safety']['EX_001'])
        self.refused(world, world.run(), 'missing')
        world.approve(check.report['gate']['gated_diff_sha256'])
        published = world.run()
        self.assertEqual(published.code, 0, published)
        self.assertEqual(published.report['live']['source_enrichment']['unreviewed_rows'], 1)

    def test_wrong_enrichment_count_or_invalid_state_rolls_back(self):
        for flag in ('enrichment_bad_count', 'enrichment_invalid'):
            with self.subTest(flag=flag):
                enriched = [row(1, source_enrichment={'fixture': 'unreviewed'}), row(2), row(3)]
                world = World(self, OLD, [enriched])
                world.engine.enrichment_contract = 'registry-source-enrichment-export/1'
                setattr(world.engine, flag, True)
                check = world.run('--check', '--detail')
                world.approve(check.report['gate']['gated_diff_sha256'])
                result = world.run()
                self.assertEqual(result.code, EXIT_FAILED, result)
                self.assertTrue(result.error['rolled_back'])
                self.assertEqual(world.file.read_bytes(), world.old_bytes)

    def refused(self, world, result, status):
        self.assertEqual(result.code, EXIT_FAILED, result)
        self.assertEqual(result.error["stage"], "gate", result)
        self.assertEqual(result.error["gate"]["status"], status)
        self.assertIs(result.error["published"], False)
        self.assertEqual(world.file.read_bytes(), world.old_bytes)
        self.assertFalse(world.previous.exists())
        self.assertEqual(world.engine.posts(), 0)
        self.assertEqual(world.engine.status()["content_hash"], digest(OLD)[:16])

    def test_shrink_is_refused_without_a_reviewed_manifest(self):
        world = World(self, OLD, [SHRUNK])
        result = world.run()
        self.refused(world, result, "missing")
        self.assertEqual(result.error["diff"]["removed"], 2)

    def test_safety_null_out_is_refused_without_a_reviewed_manifest(self):
        world = World(self, OLD, [SAFETY_NULLED])
        result = world.run()
        self.refused(world, result, "missing")
        self.assertEqual(result.error["diff"]["safety_rows"], 1)
        self.assertEqual(result.error["diff"]["became_null"], {"contraindications": 1})

    def test_dose_change_is_refused_without_a_reviewed_manifest(self):
        world = World(self, OLD, [DOSE_CHANGED])
        result = world.run()
        self.refused(world, result, "missing")
        self.assertEqual(result.error["diff"]["dose_rows"], 1)

    def test_dose_review_receipt_change_is_gated_and_publishes_with_exact_manifest(self):
        receipt = {
            "contract": "registry-dose-review-export/1",
            "audit_id": 77,
            "review_id": "accept-e2e-1",
            "row_id": 501,
            "registry_version": 3,
            "source_contract": "registry-metadata-source/3",
            "dose_sha256": "b" * 64,
        }
        receipted = [row(1, dose_review=receipt), row(2), row(3)]
        world = World(self, OLD, [receipted])
        refused = world.run()
        self.refused(world, refused, "missing")
        self.assertEqual(refused.error["diff"]["dose_rows"], 1)

        check = world.run("--check", "--detail")
        self.assertEqual(check.report["gated_diff"]["dose"]["EX_001"]["dose_review"], {"from": None, "to": receipt})
        world.approve(check.report["gate"]["gated_diff_sha256"])
        published = world.run()
        self.assertEqual(published.code, 0, published)
        self.assertEqual(world.file.read_bytes(), canonical_bytes(receipted))
        self.assertEqual(published.report["gate"]["status"], "approved")

        # Subsequent withdrawal/loss of the receipt is also gated in DOSE_FIELDS.
        world.set_db(OLD)
        lost = world.run()
        self.assertEqual(lost.code, EXIT_FAILED, lost)
        self.assertEqual(lost.error["stage"], "gate")
        self.assertEqual(lost.error["gate"]["status"], "mismatch")
        self.assertEqual(lost.error["diff"]["dose_rows"], 1)
        self.assertEqual(lost.error["diff"]["became_null"], {"dose_review": 1})

    def test_any_other_column_going_null_is_gated(self):
        world = World(self, OLD, [[row(1, instructions=None), row(2), row(3)]])
        result = world.run()
        self.refused(world, result, "missing")
        self.assertEqual(result.error["diff"]["nulled_rows"], 1)

    def test_manifest_for_the_exact_diff_allows_publication(self):
        world = World(self, OLD, [SAFETY_NULLED])
        check = world.run("--check", "--detail")
        gate = check.report["gate"]
        self.assertEqual((gate["required"], gate["status"]), (True, "missing"))
        self.assertEqual(check.report["gated_diff"]["safety"]["EX_001"]["contraindications"],
                         {"from": ["fixture contraindication"], "to": None})
        world.approve(gate["gated_diff_sha256"])
        result = world.run()
        self.assertEqual(result.code, 0, result)
        self.assertEqual(world.file.read_bytes(), canonical_bytes(SAFETY_NULLED))
        self.assertEqual(result.report["gate"]["status"], "approved")
        self.assertEqual(result.report["gate"]["reviewed_by"], "Fixture Reviewer")
        self.assertEqual(world.previous.read_bytes(), world.old_bytes)

    def test_manifest_does_not_cover_a_different_change(self):
        world = World(self, OLD, [SAFETY_NULLED])
        approved = world.run("--check").report["gate"]["gated_diff_sha256"]
        world.approve(approved)
        world.set_db([row(1, contraindications=None), row(2, precautions=None), row(3)])   # the database moved on
        self.refused(world, world.run(), "mismatch")

    def test_manifest_pinned_to_another_canonical_hash_is_refused(self):
        world = World(self, OLD, [SHRUNK])
        approved = world.run("--check").report["gate"]["gated_diff_sha256"]
        world.approve(approved, canonical_sha256="0" * 64)
        self.refused(world, world.run(), "mismatch")

    def test_manifest_without_a_named_reviewer_is_invalid(self):
        world = World(self, OLD, [SHRUNK])
        approved = world.run("--check").report["gate"]["gated_diff_sha256"]
        world.manifest.write_text(json.dumps({"approved_gated_diff_sha256": approved}), encoding="utf-8")
        self.refused(world, world.run(), "invalid")

    def test_empty_duplicate_or_malformed_ids_are_refused(self):
        for rows in ([], [row(1), row(1)], [row(1, exercise_id=None), row(2)], [row(1, exercise_id="EX_001 "), row(2)]):
            with self.subTest(rows=len(rows)):
                world = World(self, OLD, [rows])
                result = world.run()
                self.assertEqual(result.code, EXIT_FAILED, result)
                self.assertEqual(result.error["stage"], "validate", result)
                self.assertEqual(world.file.read_bytes(), world.old_bytes)
                self.assertEqual(world.engine.posts(), 0)


class ConcurrencyAndState(SyncProcessCase):
    def test_canonical_change_during_the_run_is_rejected_before_publication(self):
        world = World(self, OLD, [UNGATED, UNGATED + [row(5)]])
        result = world.run()
        self.assertEqual(result.code, EXIT_FAILED, result)
        self.assertEqual(result.error["stage"], "concurrent-change")
        self.assertIs(result.error["published"], False)
        self.assertEqual(world.file.read_bytes(), world.old_bytes)
        self.assertEqual(world.engine.posts(), 0)

    def test_canonical_change_after_publication_is_reported_not_hidden(self):
        world = World(self, OLD, [UNGATED, UNGATED, UNGATED + [row(5)]])
        result = world.run()
        self.assertEqual(result.code, EXIT_FAILED, result)
        self.assertEqual(result.error["stage"], "canonical-moved")
        self.assertIs(result.error["published"], True)
        self.assertEqual(world.file.read_bytes(), canonical_bytes(UNGATED))
        self.assertEqual(world.engine.status()["content_hash"], digest(UNGATED)[:16])

    def test_second_synchronization_is_refused_while_the_first_holds_the_lock(self):
        world = World(self, OLD, [UNGATED])
        world.engine.plan = [("slow", 4.0)]
        first = world.start()
        try:
            deadline = time.time() + 60
            while world.engine.posts() == 0 and time.time() < deadline:
                time.sleep(0.05)
            self.assertEqual(world.engine.posts(), 1, "first run never reached its reload")
            requests_before = len(world.engine.requests)
            second = world.run()
            self.assertEqual(second.code, EXIT_FAILED, second)
            self.assertEqual(second.error["stage"], "lock")
            self.assertEqual(len(world.engine.requests), requests_before, "a locked-out run must not touch the engine")
        finally:
            out, err = first.communicate(timeout=120)
        self.assertEqual(first.returncode, 0, out + err)
        self.assertEqual(world.file.read_bytes(), canonical_bytes(UNGATED))

    def test_interrupted_earlier_publication_is_recovered_using_the_kept_backup(self):
        """A run died after replacing the file: disk holds an unverified export, engine still serves the old one."""
        stale_export = [row(1), row(2), row(3), row(9)]
        world = World(self, OLD, [UNGATED], file_bytes=canonical_bytes(stale_export))
        world.previous.write_bytes(legacy_bytes(OLD))
        result = world.run()
        self.assertEqual(result.code, 0, result)
        self.assertEqual(world.file.read_bytes(), canonical_bytes(UNGATED))
        self.assertEqual(world.previous.read_bytes(), legacy_bytes(OLD), "the only copy of the live registry must survive")
        self.assertEqual(world.engine.status()["content_hash"], digest(UNGATED)[:16])

    def test_file_that_is_not_the_live_registry_and_has_no_backup_is_refused(self):
        foreign = canonical_bytes([row(7)])
        world = World(self, OLD, [UNGATED], file_bytes=foreign)
        result = world.run()
        self.assertEqual(result.code, EXIT_FAILED, result)
        self.assertEqual(result.error["stage"], "precondition")
        self.assertEqual(world.file.read_bytes(), foreign)
        self.assertEqual(world.engine.posts(), 0)

    def test_engine_already_canonical_with_a_stale_file_gets_the_file_repaired(self):
        """After an unconfirmed rollback the engine may finish loading the new registry while disk holds the old one."""
        world = World(self, UNGATED, [UNGATED], file_bytes=legacy_bytes(OLD))
        result = world.run()
        self.assertEqual(result.code, 0, result)
        self.assertEqual(world.file.read_bytes(), canonical_bytes(UNGATED))
        self.assertEqual(world.previous.read_bytes(), legacy_bytes(OLD))
        self.assertEqual(world.engine.status()["content_hash"], digest(UNGATED)[:16])

    def test_missing_read_only_directory_bind_is_refused(self):
        for mounts in ([], [{"Source": "/elsewhere", "Destination": "/registry", "RW": False}], "rw"):
            with self.subTest(mounts=mounts):
                world = World(self, OLD, [UNGATED])
                if mounts == "rw":
                    mounts = [dict(world.state["mounts"][0], RW=True)]
                world.state["mounts"] = mounts
                world.save()
                result = world.run()
                self.assertEqual(result.code, EXIT_FAILED, result)
                self.assertEqual(result.error["stage"], "precondition")
                self.assertEqual(world.file.read_bytes(), world.old_bytes)
                self.assertEqual(world.engine.posts(), 0)

    def test_engine_not_reading_the_file_is_refused(self):
        world = World(self, OLD, [UNGATED])
        world.engine.registry_source = "postgres"
        result = world.run()
        self.assertEqual(result.code, EXIT_FAILED, result)
        self.assertEqual(result.error["stage"], "precondition")
        self.assertEqual(world.file.read_bytes(), world.old_bytes)

    def test_export_failure_says_nothing_was_published_and_is_true(self):
        world = World(self, OLD, [UNGATED])
        world.state["hang"] = {"export": {"1": 0.01}}      # docker exec exits non-zero
        world.save()
        result = world.run()
        self.assertEqual(result.code, EXIT_FAILED, result)
        self.assertEqual(result.error["stage"], "export")
        self.assertIs(result.error["published"], False)
        self.assertEqual(world.file.read_bytes(), world.old_bytes)


class CheckIsReadOnly(SyncProcessCase):
    def test_check_reports_the_diff_and_changes_nothing(self):
        world = World(self, OLD, [SHRUNK])
        world.previous.write_bytes(b"kept\n")
        before = world.tree()
        result = world.run("--check")
        self.assertEqual(result.code, 1, result)
        self.assertEqual(world.tree(), before, "--check wrote into the registry directory")
        self.assertFalse(world.manifest.exists())
        self.assertEqual(world.engine.posts(), 0)
        self.assertEqual([e["kind"] for e in world.log("docker.log") if e["cmd"] == "exec"], ["export", "meta"])
        report = result.report
        self.assertEqual((report["canonical_rows"], report["canonical_hash"]), (1, digest(SHRUNK)))
        self.assertIs(report["parity"], False)
        self.assertIs(report["directory_bound"], True)
        self.assertEqual(report["live"]["content_hash"], digest(OLD)[:16])
        self.assertEqual(report["diff"]["removed"], 2)
        self.assertEqual((report["gate"]["required"], report["gate"]["status"]), (True, "missing"))
        self.assertIs(report["file"]["matches_live"], True)

    def test_check_passes_at_parity(self):
        world = World(self, OLD, [OLD], file_bytes=canonical_bytes(OLD))
        before = world.tree()
        result = world.run("--check")
        self.assertEqual(result.code, 0, result)
        self.assertEqual(world.tree(), before)
        self.assertIs(result.report["parity"], True)

    def test_configured_registry_path_must_match_published_file(self):
        for configured in ("/other/exercises.jsonl", None):
            with self.subTest(configured=configured):
                world = World(self, OLD, [OLD], file_bytes=canonical_bytes(OLD))
                world.engine.configured_file = configured
                before = world.tree()
                check = world.run("--check")
                self.assertEqual(check.code, 1, check)
                self.assertEqual(world.tree(), before)
                result = world.run()
                self.assertEqual(result.code, 1, result)
                self.assertEqual(world.engine.posts(), 0)

    def test_check_refuses_parity_without_ready_vectors(self):
        world = World(self, OLD, [OLD], file_bytes=canonical_bytes(OLD))
        world.engine.vectors_ready = False
        before = world.tree()
        result = world.run("--check")
        self.assertEqual(result.code, 1, result)
        self.assertIs(result.report["ok"], False)
        self.assertEqual(world.tree(), before)
        self.assertEqual(world.engine.posts(), 0)

    def test_phase_and_supervision_changes_require_exact_manifest(self):
        for field, value in (("allowed_phases", ["late"]), ("supervision_level", "direct")):
            with self.subTest(field=field):
                changed = [dict(r) for r in OLD]
                changed[0][field] = value
                world = World(self, OLD, [changed])
                result = world.run()
                self.assertEqual(result.code, 1, result)
                self.assertEqual(result.error["gate"]["status"], "missing")
                self.assertEqual(world.engine.posts(), 0)
                self.assertEqual(result.error["diff"]["safety_rows"], 1)

    def test_check_fails_visibly_when_disk_and_engine_disagree(self):
        """Engine serves canonical from memory but a restart would load a different file."""
        world = World(self, UNGATED, [UNGATED], file_bytes=legacy_bytes(OLD))
        result = world.run("--check")
        self.assertEqual(result.code, 1, result)
        self.assertIs(result.report["parity"], True)
        self.assertIs(result.report["file"]["matches_canonical"], False)

    def test_check_does_not_create_a_missing_directory(self):
        world = World(self, OLD, [OLD])
        shutil.rmtree(world.directory)
        result = world.run("--check")
        self.assertEqual(result.code, 1, result)
        self.assertFalse(world.directory.exists())


class InProcessUnits(unittest.TestCase):
    """The parts a Windows process run cannot observe; the module is the real script."""

    @classmethod
    def setUpClass(cls):
        added = "fcntl" not in sys.modules and importlib.util.find_spec("fcntl") is None
        if added:
            sys.modules["fcntl"] = mock.Mock(LOCK_EX=2, LOCK_NB=4)
        try:
            spec = importlib.util.spec_from_file_location("sync_production_registry_under_test", SCRIPT)
            cls.module = importlib.util.module_from_spec(spec)
            sys.dont_write_bytecode, previous = True, sys.dont_write_bytecode
            try:
                spec.loader.exec_module(cls.module)
            finally:
                sys.dont_write_bytecode = previous
        finally:
            if added:
                del sys.modules["fcntl"]

    def test_production_paths_and_containers_are_unchanged(self):
        self.assertEqual(self.module.DIRECTORY.as_posix(), "/srv/myrehab/data/prod/uzcure-v4/registry")
        self.assertEqual((self.module.BACKEND, self.module.ENGINE), (BACKEND, ENGINE))

    def test_live_readiness_requires_a_boolean(self):
        for value in ("ready", 1, 0, None, []):
            with self.subTest(value=value), mock.patch.object(self.module, "engine_request", return_value={
                "registry": {"content_hash": "fixture", "rows": 1, "vectors_ready": value},
                "settings": {"registry_source": "file", "registry_file": "/registry/exercises.jsonl"},
            }):
                with self.assertRaises(self.module.BackendError):
                    self.module.live_status()

    def test_double_io_failure_during_rollback_reports_unconfirmed_state(self):
        baseline = {"sha256": "old", "data": b"old", "bytes_sha256": "old", "rows": OLD}
        stderr = io.StringIO()
        def failed_sync(options, check_only=False):
            return self.module.roll_back(Path("/synthetic"), baseline, {}, options, "publish", "failed")
        with mock.patch.object(self.module, "sync", side_effect=failed_sync), \
                mock.patch.object(self.module, "read_registry", side_effect=[baseline, PermissionError("unreadable")]), \
                mock.patch.object(self.module, "write_atomic", side_effect=OSError("disk full")), \
                mock.patch("sys.stderr", stderr):
            code = self.module.main(["--check"])
        self.assertEqual(code, EXIT_UNCONFIRMED)
        report = json.loads(stderr.getvalue())
        self.assertEqual(report["stage"], "internal")
        self.assertEqual(report["published"], "unknown")
        self.assertEqual(report["rolled_back"], "unknown")

    def test_setup_io_failure_reports_no_publication(self):
        stderr = io.StringIO()
        with mock.patch.object(Path, "mkdir", side_effect=PermissionError("unwritable")), \
                mock.patch("sys.stderr", stderr):
            code = self.module.main([])
        self.assertEqual(code, EXIT_FAILED)
        report = json.loads(stderr.getvalue())
        self.assertEqual(report["stage"], "setup")
        self.assertIs(report["published"], False)

    def test_directory_is_fsynced_on_posix(self):
        fake_os = mock.Mock()
        fake_os.name, fake_os.O_RDONLY = "posix", 0
        fake_os.open.return_value = 41
        with mock.patch.object(self.module, "os", fake_os):
            self.module.fsync_directory(Path("/registry-dir"))
        fake_os.open.assert_called_once_with(Path("/registry-dir"), 0)
        fake_os.fsync.assert_called_once_with(41)
        fake_os.close.assert_called_once_with(41)

    def test_atomic_write_fsyncs_file_then_renames_then_fsyncs_directory(self):
        directory = Path(tempfile.mkdtemp(prefix="regsync-unit-"))
        self.addCleanup(shutil.rmtree, directory, True)
        events = []
        real_fsync, real_replace = os.fsync, os.replace
        with mock.patch.object(self.module.os, "fsync", side_effect=lambda fd: (events.append("fsync-file"), real_fsync(fd))), \
                mock.patch.object(self.module.os, "replace", side_effect=lambda a, b: (events.append("replace"), real_replace(a, b))), \
                mock.patch.object(self.module, "fsync_directory", side_effect=lambda d: events.append("fsync-directory")):
            self.module.write_atomic(directory / "exercises.jsonl", b"data\n")
        self.assertEqual(events, ["fsync-file", "replace", "fsync-directory"])
        self.assertEqual((directory / "exercises.jsonl").read_bytes(), b"data\n")
        self.assertEqual([p.name for p in directory.iterdir()], ["exercises.jsonl"])

    def test_digest_is_the_engine_content_hash(self):
        rows = [row(2, instructions={"ru": "Сгибание"}), row(1)]
        code = ("import json,sys; from uzcure_v4.registry import Registry; "
                "print(Registry(json.loads(sys.stdin.read())).content_hash)")
        out = subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", code], input=json.dumps(rows), cwd=REPO,
                             capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.module.canonical(rows)[1], out.stdout.strip())

    def test_line_separator_characters_inside_text_do_not_split_rows(self):
        rows = [row(1, instructions={"en": "one two\x0cthree"}), row(2)]
        directory = Path(tempfile.mkdtemp(prefix="regsync-unit-"))
        self.addCleanup(shutil.rmtree, directory, True)
        (directory / "f.jsonl").write_bytes(canonical_bytes(rows))
        state = self.module.read_registry(directory / "f.jsonl")
        self.assertEqual(state["sha256"], digest(rows))

    def test_gated_diff_binds_values_not_only_counts(self):
        a = self.module.registry_diff(OLD, [row(1, safety_level="caution"), row(2), row(3)])
        b = self.module.registry_diff(OLD, [row(1, safety_level="restricted"), row(2), row(3)])
        self.assertTrue(a["required"] and b["required"])
        self.assertNotEqual(a["gated_sha256"], b["gated_sha256"])
        unrelated = self.module.registry_diff(OLD, [row(1, safety_level="caution", video_url="x"), row(2), row(3), row(4)])
        self.assertEqual(a["gated_sha256"], unrelated["gated_sha256"], "ungated edits must not void an approval")
        self.assertFalse(self.module.registry_diff(OLD, UNGATED)["required"])

    def test_dose_review_receipt_gain_loss_and_replacement_are_gated_in_dose_fields(self):
        self.assertIn("dose_review", self.module.DOSE_FIELDS)
        receipt_1 = {
            "contract": "registry-dose-review-export/1",
            "audit_id": 11,
            "review_id": "accept-sync-1",
            "row_id": 101,
            "registry_version": 4,
            "source_contract": "registry-metadata-source/3",
            "dose_sha256": "a" * 64,
        }
        receipt_2 = {**receipt_1, "audit_id": 12, "review_id": "accept-sync-2"}
        with_r1 = [row(1, dose_review=receipt_1), row(2), row(3)]
        with_r2 = [row(1, dose_review=receipt_2), row(2), row(3)]

        gained = self.module.registry_diff(OLD, with_r1)
        self.assertTrue(gained["required"])
        self.assertEqual(gained["summary"]["dose_rows"], 1)
        self.assertEqual(gained["gated"]["dose"]["EX_001"]["dose_review"], {"from": None, "to": receipt_1})

        replaced = self.module.registry_diff(with_r1, with_r2)
        self.assertTrue(replaced["required"])
        self.assertEqual(replaced["summary"]["dose_rows"], 1)
        self.assertEqual(replaced["gated"]["dose"]["EX_001"]["dose_review"], {"from": receipt_1, "to": receipt_2})
        self.assertNotEqual(gained["gated_sha256"], replaced["gated_sha256"])

        lost = self.module.registry_diff(with_r1, OLD)
        self.assertTrue(lost["required"])
        self.assertEqual(lost["summary"]["dose_rows"], 1)
        self.assertEqual(lost["summary"]["became_null"], {"dose_review": 1})
        self.assertEqual(lost["gated"]["dose"]["EX_001"]["dose_review"], {"from": receipt_1, "to": None})


if __name__ == "__main__":
    unittest.main()
