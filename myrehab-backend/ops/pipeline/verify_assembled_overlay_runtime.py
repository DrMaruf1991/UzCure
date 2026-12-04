#!/usr/bin/env python3
"""V10 isolated (`--network none --read-only`) pre-deploy verification for ALL 3 built images
(`backend`, `backend-rescue`, `engine`) WITH production-valid hermetic Settings initialization,
in-process socket denial, redacted error reporting, and actual runtime module imports.

Closes V9 independent boundary 2 (`runtime-settings-results.json`):
- Overrides (never `setdefault`) environment with production-valid hermetic synthetic settings:
  `MYREHAB_ENV_FILE=""`, `ENVIRONMENT="production"`, `DB_SSLMODE="require"`,
  loopback port-9 `DATABASE_URL`, `LLM_FIXTURE_MODE="false"`, distinct random `SECRET_KEY`,
  `MYREHAB_SIGNING_KEY_V1`, `CRON_SECRET`, 32-byte URL-safe base64 `ENCRYPTION_KEY_V1` &
  `BLIND_INDEX_KEY_V1`, valid-shaped `ANTHROPIC_API_KEY`, empty `OPENAI_API_KEY`.
- Denies in-process sockets (`socket.create_connection` & `socket.socket.connect`) in addition
  to Docker `--network none`.
- Redacts all error/validation output (prints only module, exception_type, frame basenames/lines,
  Pydantic `loc`/`type` without `input`, or `missing_module` — never environment values).
- Imports real `app.core.config` and `app.db.database` (when present in `/app`), every overlaid
  `app/**/*.py` module, every overlaid `alembic/versions/*.py` migration, and every overlaid
  `uzcure_v4/**/*.py` engine module.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
from typing import Any


class V10ImageVerifyError(RuntimeError):
    """Raised when V10 isolated verification of any built image fails."""


PROBE_BACKEND = r"""
import ast, base64, hashlib, importlib, importlib.util, json, os, pathlib, py_compile, secrets, socket, sys, traceback

if os.geteuid() == 0:
    raise SystemExit("SECURITY: backend container runs as root (uid=0)")

root = pathlib.Path("/app")
target_head = sys.argv[1]
req_files = json.loads(sys.argv[2])
forb_files = json.loads(sys.argv[3])
expected_hashes = json.loads(sys.argv[4])

for f in forb_files:
    if (root / f).exists():
        raise SystemExit(f"forbidden file present: {f}")
for f in req_files:
    if not (root / f).is_file():
        raise SystemExit(f"required file missing: {f}")
head = (root / "alembic/HEAD").read_text(encoding="utf-8").strip()
if head != target_head:
    raise SystemExit(f"alembic/HEAD={head!r} != {target_head!r}")

compiled = 0
missing_imports = []
app_modules_to_import = []
alembic_files_to_load = []
for rel, exp_sha in sorted(expected_hashes.items()):
    p = root / rel
    if not p.is_file():
        raise SystemExit(f"overlay file missing in image: {rel}")
    actual_sha = hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    if actual_sha != exp_sha:
        raise SystemExit(f"overlay byte mismatch in image for {rel}: {actual_sha} != {exp_sha}")
    if p.suffix == ".py":
        py_compile.compile(str(p), cfile="/tmp/_v10check.pyc", doraise=True)
        compiled += 1
        tree = ast.parse(p.read_bytes(), rel)
        for node in ast.walk(tree):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else ([node.module] if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module else [])
            for m in mods:
                if m == "app" or m.startswith("app."):
                    base = root.joinpath(*m.split("."))
                    if not (base.with_suffix(".py").is_file() or (base / "__init__.py").is_file()):
                        missing_imports.append((m, f"{rel}:{node.lineno}"))
        if rel.startswith("app/"):
            mod_name = rel[:-len("/__init__.py")].replace("/", ".") if p.name == "__init__.py" else rel[:-3].replace("/", ".")
            if mod_name not in app_modules_to_import:
                app_modules_to_import.append(mod_name)
        elif rel.startswith("alembic/versions/"):
            alembic_files_to_load.append(p)
if missing_imports:
    raise SystemExit(f"unresolved app.* imports: {missing_imports[:10]}")

# Hermetic production-valid synthetic settings: OVERRIDE env (never setdefault), disable .env,
# keep production validators active, loopback port 9 Postgres URI, never log values.
probe_env = {
    "MYREHAB_ENV_FILE": "",
    "ENVIRONMENT": "production",
    "DEPLOYMENT_CLASS": "production",
    "DB_SSLMODE": "require",
    "DATABASE_URL": "postgresql://isolated_probe:" + secrets.token_hex(24) + "@127.0.0.1:9/isolated_probe",
    "LLM_FIXTURE_MODE": "false",
    "ANTHROPIC_API_KEY": "sk-ant-api03-" + secrets.token_hex(32),
    "OPENAI_API_KEY": "",
    "SECRET_KEY": secrets.token_hex(32),
    "ARTIFACT_SIGNING_KEY": secrets.token_hex(32),
    "MYREHAB_SIGNING_KEY_V1": secrets.token_hex(32),
    "CRON_SECRET": secrets.token_hex(32),
    "ENCRYPTION_KEY_V1": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii"),
    "BLIND_INDEX_KEY_V1": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii"),
}
os.environ.update(probe_env)

# In-process network denial (defense-in-depth alongside docker --network none)
def _net_denied(*a, **k):
    raise AssertionError("Network prohibited in V10 import probe")
socket.create_connection = _net_denied
socket.socket.connect = _net_denied

if str(root) not in sys.path:
    sys.path.insert(0, str(root))

def _fail_redacted(target_name, exc):
    payload = {
        "ok": False,
        "module": target_name,
        "exception_type": type(exc).__name__,
        "frames": [
            {"file": pathlib.Path(x.filename).name, "line": x.lineno, "function": x.name}
            for x in traceback.extract_tb(exc.__traceback__)
        ][-8:],
    }
    if hasattr(exc, "errors") and callable(exc.errors):
        payload["validation_fields"] = [
            {"loc": list(x.get("loc", ())), "type": x.get("type", "")}
            for x in exc.errors()
        ]
    elif isinstance(exc, ModuleNotFoundError):
        payload["missing_module"] = exc.name
    print(json.dumps(payload), file=sys.stderr)
    raise SystemExit(1)

core_modules = []
for core_rel, core_mod in (("app/core/config.py", "app.core.config"), ("app/db/database.py", "app.db.database")):
    if (root / core_rel).is_file():
        try:
            importlib.import_module(core_mod)
            core_modules.append(core_mod)
        except Exception as exc:
            _fail_redacted(core_mod, exc)

imported_app = []
for mod_name in app_modules_to_import:
    try:
        importlib.import_module(mod_name)
        imported_app.append(mod_name)
    except Exception as exc:
        _fail_redacted(mod_name, exc)

loaded_alembic = []
for mig_path in alembic_files_to_load:
    try:
        spec = importlib.util.spec_from_file_location(f"_v10_mig_{mig_path.stem}", mig_path)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"cannot create module spec for {mig_path.name}")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        loaded_alembic.append(mig_path.name)
    except Exception as exc:
        _fail_redacted(mig_path.name, exc)

def _verify_bootstrap_catalogue():
    # Import success does not execute the source hash/identity checks used by
    # cold-start bootstrap. Verify the actual delivered CSV in BOTH images.
    bootstrap = importlib.import_module("app.scripts.provision_canonical_registry")
    rows = bootstrap.source_rows()
    if not rows or len({row["ExerciseID"] for row in rows}) != len(rows):
        raise ValueError("Bootstrap catalogue identities are empty or duplicated")
    return len(rows)

def _verify_enrichment_packet():
    from app.services.registry_source_enrichment import load_enrichment_packet

    packet = load_enrichment_packet()
    frozen = root / "alembic/frozen/registry_source_enrichment_v1_20261129.json"
    load_enrichment_packet(frozen)
    return len(packet["enrichments"])


enrichment_rows = None
if "data/registry-import/registry_source_enrichment_v1.json" in expected_hashes:
    try:
        enrichment_rows = _verify_enrichment_packet()
    except Exception as exc:
        _fail_redacted("app.services.registry_source_enrichment.load_enrichment_packet", exc)

try:
    bootstrap_source_rows = _verify_bootstrap_catalogue()
except Exception as exc:
    _fail_redacted("app.scripts.provision_canonical_registry.source_rows", exc)

print(json.dumps({
    "ok": True,
    "uid": os.geteuid(),
    "verified_files": len(expected_hashes),
    "compiled": compiled,
    "core_modules": core_modules,
    "imported_app_modules": len(imported_app),
    "loaded_alembic_modules": len(loaded_alembic),
    "alembic_head": head,
    "bootstrap_source_rows": bootstrap_source_rows,
    "enrichment_rows": enrichment_rows,
}))
"""

PROBE_ENGINE = r"""
import hashlib, importlib, json, os, pathlib, py_compile, socket, sys, traceback

if os.geteuid() == 0:
    raise SystemExit("SECURITY: engine container runs as root (uid=0)")

root = pathlib.Path("/app")
expected_commit = sys.argv[1]
expected_hashes = json.loads(sys.argv[2])
if os.environ.get("V4_GIT_COMMIT", "") != expected_commit:
    raise SystemExit(f"V4_GIT_COMMIT={os.environ.get('V4_GIT_COMMIT')!r} != {expected_commit!r}")

def _net_denied(*a, **k):
    raise AssertionError("Network prohibited in V10 engine import probe")
socket.create_connection = _net_denied
socket.socket.connect = _net_denied

compiled = 0
eng_modules = []
for rel, exp_sha in sorted(expected_hashes.items()):
    p = root / rel
    if not p.is_file():
        raise SystemExit(f"engine overlay file missing in image: {rel}")
    actual_sha = hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    if actual_sha != exp_sha:
        raise SystemExit(f"engine overlay byte mismatch in image for {rel}: {actual_sha} != {exp_sha}")
    if p.suffix == ".py":
        py_compile.compile(str(p), cfile="/tmp/_v10eng.pyc", doraise=True)
        compiled += 1
        if rel.startswith("uzcure_v4/"):
            mod_name = rel[:-len("/__init__.py")].replace("/", ".") if p.name == "__init__.py" else rel[:-3].replace("/", ".")
            if mod_name not in eng_modules:
                eng_modules.append(mod_name)

if str(root) not in sys.path:
    sys.path.insert(0, str(root))

for mod_name in eng_modules or ["uzcure_v4"]:
    try:
        importlib.import_module(mod_name)
    except Exception as exc:
        payload = {
            "ok": False,
            "module": mod_name,
            "exception_type": type(exc).__name__,
            "frames": [
                {"file": pathlib.Path(x.filename).name, "line": x.lineno, "function": x.name}
                for x in traceback.extract_tb(exc.__traceback__)
            ][-8:],
        }
        if isinstance(exc, ModuleNotFoundError):
            payload["missing_module"] = exc.name
        print(json.dumps(payload), file=sys.stderr)
        raise SystemExit(1)

print(json.dumps({
    "ok": True,
    "uid": os.geteuid(),
    "verified_files": len(expected_hashes),
    "compiled": compiled,
    "imported_engine_modules": len(eng_modules),
    "commit": expected_commit,
}))
"""


def verify_all_three_images(
    *,
    docker_bin: str,
    staged_plan_path: Path,
    manifest_path: Path,
) -> dict[str, Any]:
    plan = json.loads(staged_plan_path.read_text(encoding="utf-8"))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    al = manifest["alembic"]
    comps = plan["components"]
    results: dict[str, Any] = {}

    for cname in ("backend", "backend-rescue"):
        c = comps[cname]
        proc = subprocess.run(
            [
                docker_bin, "run", "--rm", "--network", "none", "--read-only",
                "--tmpfs", "/tmp:rw,size=32m", "-e", "PYTHONDONTWRITEBYTECODE=1",
                "--entrypoint", "python", c["tag"], "-B", "-c", PROBE_BACKEND,
                al["target_head"],
                json.dumps(al["required_rescue_files"]),
                json.dumps(al.get("forbidden_files") or []),
                json.dumps(c["file_hashes"]),
            ],
            capture_output=True, text=True, check=False,
        )
        if proc.returncode != 0:
            raise V10ImageVerifyError(f"Isolated runtime import verification failed for {cname}: {proc.stderr.strip() or proc.stdout.strip()}")
        results[cname] = json.loads(proc.stdout.strip().splitlines()[-1])

    eng = comps["engine"]
    proc_e = subprocess.run(
        [
            docker_bin, "run", "--rm", "--network", "none", "--read-only",
            "--tmpfs", "/tmp:rw,size=32m", "-e", "PYTHONDONTWRITEBYTECODE=1",
            "--entrypoint", "python", eng["tag"], "-B", "-c", PROBE_ENGINE,
            manifest["pinned_engine_commit"],
            json.dumps(eng["file_hashes"]),
        ],
        capture_output=True, text=True, check=False,
    )
    if proc_e.returncode != 0:
        raise V10ImageVerifyError(f"Isolated runtime import verification failed for engine: {proc_e.stderr.strip() or proc_e.stdout.strip()}")
    results["engine"] = json.loads(proc_e.stdout.strip().splitlines()[-1])
    return {"verified": True, "images": results}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="V10 isolated byte + production-Settings + runtime import verification for all 3 images.")
    p.add_argument("--docker-bin", default="docker")
    p.add_argument("--staged-plan", type=Path, required=True)
    p.add_argument("--manifest", type=Path, required=True)
    args = p.parse_args(argv)
    try:
        res = verify_all_three_images(
            docker_bin=args.docker_bin,
            staged_plan_path=args.staged_plan,
            manifest_path=args.manifest,
        )
    except (V10ImageVerifyError, KeyError, json.JSONDecodeError) as exc:
        print(json.dumps({"verified": False, "error": str(exc)}), file=sys.stderr)
        return 2
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
