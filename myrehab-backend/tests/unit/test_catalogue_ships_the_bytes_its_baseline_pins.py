"""A deploy ships `git archive` output, and the catalogue check and migration v1139 hash those bytes.

Git stores these files with LF; the pinned hashes are of CRLF. Only a Windows
checkout used to match, so every archive-built staging deploy failed its
post-start check and rolled itself back, and v1139 would refuse a fresh database.
"""

import hashlib
import io
import re
import subprocess
import tarfile
from pathlib import Path

import pytest

from app.scripts.check_canonical_registry_integrity import CATALOGUE_BASELINES

REPO = Path(__file__).resolve().parents[2]
V1139 = (REPO / "alembic/versions/v1139_registry_instructions.py").read_text()
PINNED = {f"data/registry-import/{name}": sha for name, sha in CATALOGUE_BASELINES.items()}
PINNED["alembic/data/registry_instructions_v1139.json"] = re.search(r'"([0-9a-f]{64})"', V1139)[1]


def _shipped_bytes(path):
    """The bytes a deploy ships for `path`.

    In a git checkout: `git archive` of HEAD, exactly what the deploy runs. In an assembled
    tree (host-integration/assemble.sh writes ASSEMBLY.txt; the release gate runs there) the
    files on disk ARE `git archive` output, so they are read as they are. Anything else (a
    copied working tree, whose line endings follow the machine) proves nothing and skips.
    """
    if (REPO / ".git").exists():
        archive = subprocess.run(
            ["git", "archive", "--worktree-attributes", "HEAD", path],
            cwd=REPO,
            capture_output=True,
            check=True,
        ).stdout
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            return tar.extractfile(path).read()
    if (REPO / "ASSEMBLY.txt").exists():
        return (REPO / path).read_bytes()
    pytest.skip("neither a git checkout nor an assembled tree: the shipped bytes are not here")


@pytest.mark.parametrize("path", sorted(PINNED))
def test_an_archived_pinned_file_matches_its_hash(path):
    shipped = _shipped_bytes(path)

    assert hashlib.sha256(shipped).hexdigest() == PINNED[path]
