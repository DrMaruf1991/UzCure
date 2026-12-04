"""The pre-deploy gate tests the dependency set the release image will run.

The gate ran its suite and its dependency audit in whatever virtualenv the
operator had (`.venv/bin/python`). Nothing tied that environment to the commit
being released. Measured 3 Oct 2026: the image the release gates had been run
in differed from a fresh install of main's requirements.txt in 11 runtime
packages, among them starlette 1.6.0 vs 1.7.0 and oauthlib 3.3.1 vs 4.0.0. The
audit flagged oauthlib from that stale environment and could have missed a
package that only the real image carried.

`compare` states every difference between two installed sets. The CLI reads the
installed set of a candidate image (built by the gate from the exact commit)
and of the interpreter running this script, with the same reader on both sides,
and exits 1 on any difference, naming each one.

    python scripts/gate_environment.py --image myrehab-gate-test:<sha12> [--receipt FILE]
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from typing import Mapping

# Run on both sides, so neither depends on pip's freeze format.
READER = (
    "import importlib.metadata as m, json, sys\n"
    "seen = {}\n"
    "for d in m.distributions():\n"
    "    name = d.metadata['Name']\n"
    "    if name and d.version:\n"
    "        seen[name] = d.version\n"
    "print(json.dumps({'python': '%d.%d.%d' % sys.version_info[:3], 'packages': seen}))\n"
)

# Packaging tools are not dependencies of the application; pip upgrades itself in the Dockerfile.
_TOOLING = frozenset({"pip", "setuptools", "wheel"})


def normalize(name: str) -> str:
    """PEP 503: PyJWT, pyjwt and py_jwt name one distribution."""
    return re.sub(r"[-_.]+", "-", name).lower()


def installed(snapshot: Mapping[str, str]) -> dict[str, str]:
    return {normalize(n): v for n, v in snapshot.items() if normalize(n) not in _TOOLING}


def compare(expected: Mapping, actual: Mapping) -> list[str]:
    """Every difference, as one line each; empty means the environments match.

    `expected` is the candidate image, `actual` the environment the gate runs in.
    Python must agree to the minor version (3.12.x); the patch is reported, not
    failed, because the image's base tag floats within it.
    """
    problems: list[str] = []
    want_py, have_py = expected["python"].split("."), actual["python"].split(".")
    if want_py[:2] != have_py[:2]:
        problems.append(f"python: image {expected['python']}, gate {actual['python']}")
    want, have = installed(expected["packages"]), installed(actual["packages"])
    for name in sorted(want.keys() | have.keys()):
        if name not in have:
            problems.append(f"{name}: image {want[name]}, gate missing")
        elif name not in want:
            problems.append(f"{name}: image missing, gate {have[name]}")
        elif want[name] != have[name]:
            problems.append(f"{name}: image {want[name]}, gate {have[name]}")
    return problems


def image_snapshot(image: str) -> dict:
    out = subprocess.run(
        ["docker", "run", "--rm", "--entrypoint", "python", image, "-c", READER],
        capture_output=True, text=True, check=True,
    ).stdout
    return json.loads(out.strip().splitlines()[-1])


def local_snapshot() -> dict:
    namespace: dict = {}
    from contextlib import redirect_stdout
    from io import StringIO

    buffer = StringIO()
    with redirect_stdout(buffer):
        exec(READER, namespace)  # noqa: S102 - the fixed reader above, not input
    return json.loads(buffer.getvalue())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--image", required=True, help="the candidate test image (release image + requirements-dev.txt)")
    parser.add_argument("--receipt", help="write both snapshots and the verdict here as JSON")
    args = parser.parse_args(argv)
    try:
        expected = image_snapshot(args.image)
    except (subprocess.CalledProcessError, ValueError, IndexError) as exc:
        print(f"gate environment: could not read the installed set of {args.image} ({exc}) — refusing")
        return 1
    actual = local_snapshot()
    problems = compare(expected, actual)
    if args.receipt:
        with open(args.receipt, "w", encoding="utf-8") as handle:
            json.dump({"image": args.image, "image_set": expected, "gate_set": actual,
                       "differences": problems}, handle, indent=1, sort_keys=True)
    count = len(installed(expected["packages"]))
    if problems:
        print(f"gate environment: {sys.executable} does NOT match {args.image} "
              f"({len(problems)} difference(s)); the suite would test another dependency set:")
        for line in problems:
            print(f"  {line}")
        return 1
    print(f"gate environment: {sys.executable} matches {args.image}: python "
          f"{actual['python']} (image {expected['python']}), {count} packages, same versions")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
