"""A fake monotonic clock confined to ONE module under test.

Full suite 261b04e ended in a pytest INTERNALERROR at test 3818: a test patched
the GLOBAL `time.monotonic` with a finite iterator, and the gate's progress
plugin (any plugin, any library) read the drained clock -> StopIteration ->
the whole session aborted. A test's fake belongs to its subject: replace the
module's own `time` binding with a proxy whose `monotonic` is the fake and
every other attribute is the real `time` module.
"""
from __future__ import annotations

import time as _time
from typing import Any, Callable


class _ModuleClock:
    def __init__(self, monotonic: Callable[[], float]):
        self.monotonic = monotonic

    def __getattr__(self, name: str) -> Any:
        return getattr(_time, name)


def patch_module_clock(monkeypatch: Any, module: Any, monotonic: Callable[[], float]) -> None:
    """`module.time.monotonic` reads `monotonic`; the global `time` is untouched."""
    monkeypatch.setattr(module, "time", _ModuleClock(monotonic))
