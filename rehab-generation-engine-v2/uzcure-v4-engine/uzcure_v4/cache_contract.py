"""Cache identity for the exact installed Python implementation, never credentials.

Hash every package source, including prompts, wire schemas, validation and the
platform adapter. A future module joins automatically. Only new request keys
change; stored jobs remain addressable by their existing IDs.
"""
import hashlib
import json
from pathlib import Path


def code_contract_hash(package: Path | None = None) -> str:
    root = package if package is not None else Path(__file__).resolve().parent
    sources = set(root.rglob("*.py"))
    # Immutable clinical/reference data changes behavior just as prompts and code do.
    # Runtime caches, credentials and uploads live outside this package data directory.
    data = root / "data"
    if data.is_dir():
        sources.update(path for path in data.rglob("*") if path.is_file()
                       and "__pycache__" not in path.parts and path.suffix != ".pyc")
    files = sorted(sources)
    if not files:
        raise RuntimeError("Installed v4 source contract is unavailable")
    manifest = [(path.relative_to(root).as_posix(), hashlib.sha256(path.read_bytes()).hexdigest())
                for path in files]
    return hashlib.sha256(json.dumps(manifest, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()