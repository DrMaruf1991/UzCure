"""Write or check contract/fixtures/patient/*.json (host routes; R2 patient history).

    python scripts/build_patient_history_contract.py          # write
    python scripts/build_patient_history_contract.py --check  # exit 1 on drift

Runs ONLY in the tree host-integration/assemble.sh builds: the fixtures are the
responses of host routes (GET /api/plans/my/current?plan_id=, GET
/api/patient/documents, POST /api/tasks/{id}/start|complete). The generator is
tests/integration/test_patient_history_contract.py; in write mode it writes, in
check mode it is the drift test. Copy the written files back into the v2 tree.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEST = "tests/integration/test_patient_history_contract.py"


def main(argv: list[str]) -> int:
    if not (ROOT / "app" / "api" / "endpoints" / "patient_documents.py").exists():
        print("host routes absent: run in the assembled tree (host-integration/assemble.sh)")
        return 2
    env = dict(os.environ)
    if "--check" not in argv:
        env["WRITE_PATIENT_HISTORY_CONTRACT"] = "1"
    result = subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-rs", TEST],
                            cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8")
    print(result.stdout[-4000:], result.stderr[-2000:], sep="\n")
    # A skipped run proves nothing: exactly one passed test is the answer.
    if result.returncode != 0 or "1 passed" not in result.stdout:
        print("patient history contract: FAILED or not run")
        return 1
    print("patient history contract matches" if "--check" in argv else "wrote contract/fixtures/patient")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
