"""No test replaces a function of the GLOBAL `time` module.

Full suite 261b04e aborted (pytest INTERNALERROR at test 3818) because one test
replaced the global `time.monotonic` with a finite iterator and a plugin read
it. Every module-level clock fake goes through tests._clock.patch_module_clock,
which replaces only the tested module's own `time` binding.
"""
from __future__ import annotations

import re
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]
GLOBAL_CLOCK_PATCH = re.compile(
    r"""setattr\(\s*(?:[A-Za-z_][\w.]*\.)?time\s*,\s*["'](?:monotonic|time|perf_counter|sleep|monotonic_ns|time_ns)["']"""
    r"""|setattr\(\s*["']time\.(?:monotonic|time|perf_counter|sleep|monotonic_ns|time_ns)["']"""
)


def test_no_test_patches_a_function_of_the_global_time_module():
    offenders = [
        f"{path.relative_to(TESTS)}:{number}"
        for path in TESTS.rglob("*.py")
        if path.name != Path(__file__).name
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1)
        if GLOBAL_CLOCK_PATCH.search(line)
    ]
    assert offenders == [], f"use tests._clock.patch_module_clock instead: {offenders}"
