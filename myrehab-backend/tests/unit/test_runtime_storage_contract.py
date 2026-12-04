"""Contract: a writable location is CONFIGURATION, and storage failure degrades
one upload - never the process.

Live proof of the defect (production-equivalent analogue, 2026-08-30): two
endpoint modules each derived their upload directory from ``__file__`` and each
landed inside the source package, then created it at IMPORT time::

    OSError: [Errno 30] Read-only file system: '/app/app/uploads'
    [ERROR] Reason: Worker failed to boot.

The container image's own contract says every runtime write lives under
``/app`` - i.e. ``/app/uploads``, the PARENT of the ``app`` package.
"""

from pathlib import Path

import pytest

from app.core import storage
from app.core.config import settings


def test_default_upload_root_is_outside_the_source_package():
    package_root = Path(storage.__file__).resolve().parent.parent  # .../app
    root = storage.upload_root()

    assert root.name == "uploads"
    assert root.parent == package_root.parent
    assert package_root not in root.parents and root != package_root
    # The exact regression: the old derivation produced <package>/uploads.
    assert root != package_root / "uploads"


def test_upload_root_is_configuration(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "UPLOAD_ROOT", str(tmp_path / "vol"), raising=False)

    assert storage.upload_root() == (tmp_path / "vol").resolve()

    monkeypatch.setattr(settings, "UPLOAD_ROOT", "  ", raising=False)
    assert storage.upload_root().name == "uploads"  # blank falls back to the default


def test_directories_are_created_lazily_not_at_import(monkeypatch, tmp_path):
    root = tmp_path / "vol"
    monkeypatch.setattr(settings, "UPLOAD_ROOT", str(root), raising=False)
    assert not root.exists()  # importing app.core.storage created nothing

    created = storage.mdt_chat_dir(42)

    assert created == (root / "mdt_chat" / "42").resolve()
    assert created.is_dir()
    assert storage.mdt_chat_dir(42) == created  # idempotent


def test_unwritable_storage_raises_a_typed_error_instead_of_killing_the_process(
    monkeypatch, tmp_path
):
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("this is a file, so mkdir beneath it must fail")
    monkeypatch.setattr(settings, "UPLOAD_ROOT", str(blocker / "vol"), raising=False)

    with pytest.raises(storage.StorageUnavailable):
        storage.mdt_chat_dir(1)


def test_no_module_derives_a_writable_path_from_its_own_location():
    """Recurrence guard for the whole class, not just the two known sites."""

    app_root = Path(storage.__file__).resolve().parent.parent
    canonical = Path(storage.__file__).resolve()  # the one module allowed to derive it
    offenders: list[str] = []
    for path in app_root.rglob("*.py"):
        if path.resolve() == canonical:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for number, line in enumerate(text.splitlines(), start=1):
            if "__file__" not in line:
                continue
            if any(token in line for token in ("uploads", "upload_dir", "UPLOAD_DIR")):
                offenders.append(f"{path.relative_to(app_root)}:{number}: {line.strip()}")
        # Import-time mkdir on a module-level constant is the other half of the
        # defect: it turns an unwritable volume into a boot failure.
        for number, line in enumerate(text.splitlines(), start=1):
            stripped = line.strip()
            if stripped.startswith(("MDT_CHAT_UPLOAD_DIR", "CHAT_UPLOAD_DIR")) and "mkdir" in stripped:
                offenders.append(f"{path.relative_to(app_root)}:{number}: {stripped}")

    assert offenders == [], "writable paths must come from app.core.storage: " + "; ".join(offenders)
