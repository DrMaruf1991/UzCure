"""Adversarial native filesystem tests; synthetic bytes, no deployment claim."""

import os
import stat

import pytest

from app.core.managed_media_storage import CHUNK_BYTES, MediaStorageError, NativeMediaStore
from tests.unit.test_managed_media_storage import native as native_fixture, stage

native = native_fixture


def observe_fsync(monkeypatch):
    original = os.fsync
    calls = []

    def fsync(fd):
        info = os.fstat(fd)
        calls.append((info.st_dev, info.st_ino, stat.S_ISDIR(info.st_mode)))
        return original(fd)

    monkeypatch.setattr(os, "fsync", fsync)
    return calls


def test_constructor_syncs_private_root_after_creating_objects_entry(tmp_path, monkeypatch):
    if os.name != "posix":
        pytest.skip("Actual directory descriptor fsync requires the POSIX deployment")
    source, private = tmp_path / "source", tmp_path / "private"
    source.mkdir(mode=0o700)
    private.mkdir(mode=0o700)
    calls = observe_fsync(monkeypatch)
    NativeMediaStore(source, private)
    info = private.stat()
    assert (info.st_dev, info.st_ino, True) in calls, {
        "expected_private_directory": (info.st_dev, info.st_ino), "observed_fsync": calls,
    }


def test_stage_syncs_objects_parent_after_creating_uuid_entry(native, monkeypatch):
    _, _, private = native
    calls = observe_fsync(monkeypatch)
    stage(native)
    info = (private / "objects").stat()
    assert (info.st_dev, info.st_ino, True) in calls, {
        "expected_objects_directory": (info.st_dev, info.st_ino), "observed_fsync": calls,
    }


@pytest.mark.parametrize("mutation", ["append", "truncate"])
def test_midstream_size_change_is_refused_before_next_yield(native, mutation):
    store, _, private = native
    item = stage(native, b"a" * CHUNK_BYTES + b"b" * CHUNK_BYTES)
    iterator = store.iter_verified(item)
    try:
        assert next(iterator) == b"a" * CHUNK_BYTES
        path = private / item.storage_key
        path.chmod(0o600)
        with path.open("r+b") as file:
            if mutation == "append":
                file.seek(0, os.SEEK_END)
                file.write(b"x")
            else:
                file.truncate(CHUNK_BYTES + 1)
        with pytest.raises(MediaStorageError, match="identity"):
            next(iterator)
    finally:
        iterator.close()
