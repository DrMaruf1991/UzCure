"""OP-10: every runtime requirement is installed for a reason; the stale lock is visible.

Measured on 65b73a6 (AST scan of every import in app/, scripts/ and alembic/ of the host backend at
6a240767 and of this engine, plus a text search for dynamic imports, `EmailStr` and `http2=True`):
`reportlab`, `tenacity`, `pyyaml` and `email-validator` were pinned in requirements.txt - and so installed
in the clinical runtime image - while nothing imports or otherwise uses them. They are removed. A package
pip still needs for another dependency is installed by that dependency's own metadata.

Each remaining requirement names who uses it: a module of this engine (checked here by import), or the
host / an implicit use, stated with the reason (this repository cannot scan the host tree).

(Historical, fixed 2026-10-09 by R11:) requirements.lock was the `pip freeze` of an old production image. It disagrees with requirements.txt on
direct pins and still lists pytest and pytest-asyncio, which the requirements-dev split removed from the
image. Rewriting it by hand would fabricate a record; it is regenerated inside the built image
(`docker run --rm --entrypoint sh <image> -c 'pip freeze' > requirements.lock`). The strict xfail below
turns green - and fails the run - the moment it is, so its marker is removed with the regeneration.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_REQ = re.compile(r"^\s*(?P<name>[A-Za-z0-9._-]+)\s*(?:\[[^\]]*\])?\s*==\s*(?P<version>[^\s;#]+)")

# distribution -> the import names that count as a use of it.
IMPORTS: dict[str, tuple[str, ...]] = {
    "fastapi": ("fastapi",),
    "pydantic": ("pydantic",),
    "pydantic-settings": ("pydantic_settings",),
    "jsonschema": ("jsonschema",),
    "sqlalchemy": ("sqlalchemy",),
    "numpy": ("numpy",),
    "alembic": ("alembic",),
    "PyJWT": ("jwt",),
    "bcrypt": ("bcrypt",),
    "anthropic": ("anthropic",),
    "openai": ("openai",),
    "tiktoken": ("tiktoken",),
    "httpx": ("httpx",),
    "google-auth": ("google.auth", "google.oauth2"),
    "python-dotenv": ("dotenv",),
    "cachetools": ("cachetools",),
    "slowapi": ("slowapi",),
    "redis": ("redis",),
    "cryptography": ("cryptography",),
}

# Requirements whose user is not an import in this repository, and who it is.
NOT_AN_ENGINE_IMPORT: dict[str, str] = {
    "uvicorn": "ASGI server: host start.sh runs gunicorn with the uvicorn worker class",
    "gunicorn": "process manager: host start.sh",
    "psycopg2-binary": "SQLAlchemy's PostgreSQL driver, selected by the DATABASE_URL scheme",
    "python-multipart": "FastAPI's form/file parsing (host document upload endpoints)",
    "h2": "httpx HTTP/2: app/services/notification_service.py opens AsyncClient(http2=True)",
    "google-genai": "host app/services/llm_router.py (non-engine router)",
    "PyMuPDF": "host app/api/endpoints/document_upload.py (fitz)",
    "python-docx": "host app/api/endpoints/document_upload.py",
    "Pillow": "host app/api/endpoints/document_upload.py",
    "pytesseract": "host app/api/endpoints/document_upload.py",
    "clamd": "host app/core/malware_scan.py",
    "apscheduler": "host app/services/background_scheduler.py",
    "opentelemetry-api": "durable W3C trace correlation and generation spans",
    "opentelemetry-sdk": "in-process sanitized console tracing",
    "opentelemetry-instrumentation-fastapi": "host FastAPI request instrumentation (v1.1)",
}

TEST_ONLY = ("pytest", "pytest-asyncio", "pytest-socket", "hypothesis")


def _pins(path: Path) -> dict[str, str]:
    pins = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        match = _REQ.match(raw.split("#", 1)[0])
        if match:
            pins[match["name"].lower()] = match["version"]
    return pins


def _imported() -> set[str]:
    names: set[str] = set()
    for folder in ("app", "scripts", "alembic"):
        for path in (ROOT / folder).rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        parts = alias.name.split(".")
                        names.update(".".join(parts[: i + 1]) for i in range(len(parts)))
                elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                    parts = node.module.split(".")
                    names.update(".".join(parts[: i + 1]) for i in range(len(parts)))
    return names


def test_every_runtime_requirement_names_its_user():
    runtime = _pins(ROOT / "requirements.txt")
    declared = {name.lower() for name in (*IMPORTS, *NOT_AN_ENGINE_IMPORT)}
    assert sorted(set(runtime) - declared) == [], "a runtime requirement nobody is known to use"
    assert sorted(declared - set(runtime)) == [], "a declared user for a requirement that is gone"
    imported = _imported()
    unused = [dist for dist, modules in IMPORTS.items() if not any(m in imported for m in modules)]
    assert unused == [], f"declared as imported by this engine, imported by nothing: {unused}"


def test_no_test_package_is_a_runtime_requirement():
    runtime = _pins(ROOT / "requirements.txt")
    assert not [name for name in TEST_ONLY if name in runtime]
    dev = _pins(ROOT / "requirements-dev.txt")
    assert "pytest" in dev and "pytest-asyncio" in dev


def test_the_lock_records_the_image_requirements_txt_builds():
    """R11 (2026-10-09): requirements.lock is the image's ONLY Python input (Dockerfile: --no-deps
    --require-hashes). It was regenerated with hashes from requirements.txt, constrained to the
    installed set of the deployed gate-green image; the xfail that tracked the stale freeze is gone."""
    runtime = _pins(ROOT / "requirements.txt")
    lock = _pins(ROOT / "requirements.lock")
    disagreements = {name: (pin, lock.get(name)) for name, pin in runtime.items() if lock.get(name) != pin}
    assert disagreements == {}, disagreements
    assert not [name for name in TEST_ONLY if name in lock]


def test_every_locked_package_carries_its_hashes():
    lines = (ROOT / "requirements.lock").read_text(encoding="utf-8").splitlines()
    entries: list[list[str]] = []
    for line in lines:
        if line[:1].isalnum():
            entries.append([line])
        elif entries:
            entries[-1].append(line)
    pinned = [e for e in entries if _REQ.match(e[0])]
    assert len(pinned) == len(_pins(ROOT / "requirements.lock")) > 0
    unhashed = [e[0] for e in pinned if not any("--hash=sha256:" in line for line in e)]
    assert unhashed == []
