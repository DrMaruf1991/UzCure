"""One authoritative definition of where the application writes at runtime.

Runtime-writable state must never be located by module position. Two endpoint
modules each derived their upload directory from ``__file__`` and each landed
INSIDE the source package (``/app/app/uploads``), which is the read-only mount
in every hardened deployment. Both did the ``mkdir`` at IMPORT time, so the
unwritable path was not a failed upload - it was a worker that could not boot:

    OSError: [Errno 30] Read-only file system: '/app/app/uploads'
    [ERROR] Reason: Worker failed to boot.

(reproduced 2026-08-30 in the production-equivalent analogue; latent in
production only because its source tree happens to be writable.)

The invariant this module owns: **a writable location is configuration, and a
storage problem degrades an upload, never the process.** Every consumer takes
its directory from here, so a new upload feature cannot reintroduce either half
of the defect, and the directory is created lazily on first write rather than at
import.
"""

from __future__ import annotations

from pathlib import Path

from app.core.config import settings


class StorageUnavailable(RuntimeError):
    """The configured storage root exists but cannot be written to."""


def upload_root() -> Path:
    """Root of runtime-writable uploads.

    ``UPLOAD_ROOT`` when configured; otherwise the parent of the installed
    ``app`` package - ``/app/uploads`` in the container image, matching the
    Dockerfile's stated contract that every runtime write lives under ``/app``.
    Never a path inside the package itself.
    """

    configured = (settings.UPLOAD_ROOT or "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    # app/core/storage.py -> app/core -> app -> <package parent>
    return Path(__file__).resolve().parent.parent.parent / "uploads"


def upload_dir(*parts: str | int) -> Path:
    """Return a writable upload directory, creating it on first use.

    Lazy by design: import-time creation turned an unwritable volume into a
    boot failure for the whole API. Raises :class:`StorageUnavailable` so a
    caller degrades one upload request instead of the process.
    """

    target = upload_root().joinpath(*(str(part) for part in parts))
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise StorageUnavailable(
            f"upload directory is not writable: {target} (set UPLOAD_ROOT to a writable volume)"
        ) from exc
    return target


def mdt_chat_dir(*parts: str | int) -> Path:
    """MDT chat attachment directory, shared by every MDT endpoint module."""

    return upload_dir("mdt_chat", *parts)
