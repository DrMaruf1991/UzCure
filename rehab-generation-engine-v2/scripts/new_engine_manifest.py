"""Write NEW_ENGINE_FILE_MANIFEST.json for a commit of this repository.

    python scripts/new_engine_manifest.py [<commit>]

Each entry is read from the committed git blob (not the working tree), so the manifest is reproducible from
the commit alone. Every file is classified against OLD_ENGINE_FILE_MANIFEST.json: unchanged (same bytes as
the old engine's copy), modified (same path, different bytes) or new (no old counterpart).
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SELF = {"NEW_ENGINE_FILE_MANIFEST.json"}


def main(argv: list[str]) -> int:
    commit = subprocess.run(["git", "-C", str(ROOT), "rev-parse", argv[1] if len(argv) > 1 else "HEAD"],
                            capture_output=True, text=True, check=True).stdout.strip()
    old = json.loads((ROOT / "OLD_ENGINE_FILE_MANIFEST.json").read_text(encoding="utf-8"))["files"]
    listing = subprocess.run(["git", "-C", str(ROOT), "ls-tree", "-r", commit], capture_output=True, text=True,
                             check=True).stdout.splitlines()
    files, counts = {}, {"unchanged": 0, "modified": 0, "new": 0}
    for line in listing:
        meta, path = line.split("\t", 1)
        mode, kind, _ = meta.split()
        if kind != "blob" or path in SELF:
            continue
        data = subprocess.run(["git", "-C", str(ROOT), "show", f"{commit}:{path}"], capture_output=True,
                              check=True).stdout
        sha = hashlib.sha256(data).hexdigest()
        status = "new" if path not in old else ("unchanged" if old[path]["sha256"] == sha else "modified")
        counts[status] += 1
        files[path] = {"sha256": sha, "bytes": len(data), "mode": mode, "vs_old": status}
    removed = sorted(set(old) - set(files))
    manifest = {"meta": {"repository": "rehab-generation-engine-v2", "commit": commit, "counts": counts,
                         "removed_from_old_copy": len(removed)},
                "files": files, "removed_from_old_copy": removed}
    (ROOT / "NEW_ENGINE_FILE_MANIFEST.json").write_text(json.dumps(manifest, indent=1, ensure_ascii=False) + "\n",
                                                        encoding="utf-8", newline="\n")
    print(json.dumps(manifest["meta"], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
