"""host-integration/assemble.sh applies exactly the host-integration patches, each by a real path.

720fb98 merged a patch loop holding a literal backslash-n; `bash -n` accepted it, and the assembly
then died with "can't open patch 'n'". This reads the apply loop the way the shell will (shlex) and
requires every word to be an existing patch, every patch to be applied, and ASSEMBLY.txt to hash the
same set.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = (ROOT / "host-integration" / "assemble.sh").read_text(encoding="utf-8")
PATCHES = sorted(p.name for p in (ROOT / "host-integration").glob("*.patch"))


def test_the_apply_loop_names_every_patch_by_an_existing_path():
    from tests.host_patches import applied_host_patches

    names = applied_host_patches()
    assert all(n.endswith(".patch") and "/" not in n for n in names), names
    assert len(names) == len(set(names)), names
    assert sorted(names) == PATCHES
    # the apply loop iterates the array and resolves each name under host-integration/
    assert 'for name in "${HOST_PATCHES[@]}"; do' in SCRIPT
    assert 'p="host-integration/$name"' in SCRIPT


def test_assembly_record_hashes_the_same_patches():
    # ASSEMBLY.txt hashes the same array, never a second list
    assert re.search(r'\n  for p in "\$\{HOST_PATCHES\[@\]\}"; do\n    echo "patch_sha256', SCRIPT), "ASSEMBLY.txt does not hash HOST_PATCHES"
    assert SCRIPT.count("patch_sha256 ") == 1
