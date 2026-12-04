"""The host-integration patches assemble.sh applies, read from its one list (HOST_PATCHES).

assemble.sh named the patches twice (the apply loop and ASSEMBLY.txt) and three tests found them by
searching the script for literal ``host-integration/<name>`` strings - four copies of one list
(Patient 360 candidate 47, 2026-10-18, after candidate 46 failed its gate on two copies of another
list). The script now declares ``HOST_PATCHES=(...)`` once; every reader parses it here, the way the
shell will (shlex), so a patch that is not in the array is not applied and no test pretends it is.
"""
from __future__ import annotations

import re
import shlex
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = ROOT / "host-integration" / "assemble.sh"


def script() -> str:
    return SCRIPT_PATH.read_text(encoding="utf-8")


def applied_host_patches() -> list[str]:
    """The patch file names, in apply order."""
    match = re.search(r"^HOST_PATCHES=\((.*?)\)\s*$", script(), re.M | re.S)
    assert match, "assemble.sh declares no HOST_PATCHES=(...) array"
    return shlex.split(match.group(1).replace("\\\n", " "))
