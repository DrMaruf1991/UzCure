"""Synthetic native storage only: no grants, clinical video, network or playback."""

from dataclasses import replace
import hashlib
import os
from pathlib import Path

import pytest

from app.core.managed_media_storage import (
    CHUNK_BYTES, MediaStorageError, NativeMediaStore, UnsupportedMediaStoragePlatform,
)


def test_storage_platform_capability_is_explicit(tmp_path):
    source = tmp_path / "source"
    private = tmp_path / "private"
    source.mkdir(mode=0o700)
    private.mkdir(mode=0o700)
    if os.name != "posix":
        with pytest.raises(UnsupportedMediaStoragePlatform):
            NativeMediaStore(source, private)
    else:
        NativeMediaStore(source, private)


@pytest.fixture
def native(tmp_path):
    if os.name != "posix":
        pytest.skip("Native filesystem invariants execute on the supported POSIX deployment")
    source = tmp_path / "source"
    private = tmp_path / "private"
    source.mkdir(mode=0o700)
    private.mkdir(mode=0o700)
    return NativeMediaStore(source, private), source, private


def stage(native, content=b"synthetic local bytes"):
    store, source, _ = native
    path = source / "input.mp4"
    path.write_bytes(content)
    descriptor = store.stage_local(path, expected_sha256=hashlib.sha256(content).hexdigest(),
                                   expected_size=len(content), content_type="video/mp4")
    return descriptor


def test_native_full_and_ranges_verify_exact_chunks(native):
    store, _, _ = native
    content = b"a" * CHUNK_BYTES + b"b" * CHUNK_BYTES + b"tail"
    item = stage(native, content)
    assert b"".join(store.iter_verified(item)) == content
    assert b"".join(store.iter_verified(item, start=CHUNK_BYTES-2, end=CHUNK_BYTES+2)) == b"aabbb"
    assert b"".join(store.iter_verified(item, start=len(content)-1, end=len(content)-1)) == b"l"
    assert len(item.chunk_sha256) == 3 and item.chunk_bytes == CHUNK_BYTES


def test_native_190_mib_is_staged_and_read_without_full_materialization(native):
    store, source, _ = native
    path = source / "large.mp4"
    block = b"s" * CHUNK_BYTES
    digest = hashlib.sha256()
    with path.open("wb") as stream:
        for _ in range(190):
            stream.write(block)
            digest.update(block)
    item = store.stage_local(path, expected_sha256=digest.hexdigest(), expected_size=190*CHUNK_BYTES,
                             content_type="video/mp4")
    measured = hashlib.sha256()
    count = 0
    for chunk in store.iter_verified(item):
        assert len(chunk) <= CHUNK_BYTES
        count += len(chunk)
        measured.update(chunk)
    assert count == 190 * CHUNK_BYTES and measured.hexdigest() == digest.hexdigest()


@pytest.mark.parametrize("bad", ["hash", "size"])
def test_registration_refuses_mismatched_server_identity_and_cleans_temp(native, bad):
    store, source, private = native
    path = source / "input.mp4"
    path.write_bytes(b"synthetic")
    with pytest.raises(MediaStorageError):
        store.stage_local(path, expected_sha256="0"*64 if bad == "hash" else hashlib.sha256(b"synthetic").hexdigest(),
                          expected_size=10 if bad == "size" else 9, content_type="video/mp4")
    assert list((private / "objects").iterdir()) == []


def test_changed_native_chunk_is_refused_before_its_bytes_are_yielded(native):
    store, _, private = native
    item = stage(native, b"a"*CHUNK_BYTES + b"b"*8)
    path = private / item.storage_key
    path.chmod(0o600)
    with path.open("r+b") as stream:
        stream.seek(CHUNK_BYTES)
        stream.write(b"changed!")
    iterator = store.iter_verified(item)
    assert next(iterator) == b"a"*CHUNK_BYTES
    with pytest.raises(MediaStorageError, match="identity"):
        next(iterator)


def test_truncated_object_is_refused_even_for_an_earlier_range(native):
    store, _, private = native
    item = stage(native)
    path = private / item.storage_key
    path.chmod(0o600)
    path.write_bytes(b"x")
    with pytest.raises(MediaStorageError):
        next(store.iter_verified(item, start=0, end=0))


def test_source_symlink_parent_symlink_and_outside_path_are_refused(native, tmp_path):
    store, source, _ = native
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"secret")
    (source / "link.mp4").symlink_to(outside)
    (source / "directory").symlink_to(tmp_path, target_is_directory=True)
    for path in (outside, source / "link.mp4", source / "directory/outside.mp4", source / "../outside.mp4"):
        with pytest.raises(MediaStorageError):
            store.stage_local(path, expected_sha256=hashlib.sha256(b"secret").hexdigest(),
                              expected_size=6, content_type="video/mp4")


def test_fifo_source_is_refused_without_waiting_for_a_writer(native):
    store, source, _ = native
    path = source / "fifo.mp4"
    os.mkfifo(path)
    with pytest.raises(MediaStorageError):
        store.stage_local(path, expected_sha256="a"*64, expected_size=1, content_type="video/mp4")


def test_uuid_collision_never_overwrites_an_existing_object(native, monkeypatch):
    from uuid import UUID
    from app.core import managed_media_storage

    monkeypatch.setattr(managed_media_storage, "uuid4", lambda: UUID("12345678-1234-4234-8234-123456789abc"))
    store, _, _ = native
    item = stage(native)
    with pytest.raises(MediaStorageError):
        stage(native, b"different bytes")
    assert b"".join(store.iter_verified(item)) == b"synthetic local bytes"


def test_invalid_range_and_forged_storage_key_are_refused(native):
    store, _, _ = native
    item = stage(native)
    for start, end in ((-1, 1), (1, 0), (0, item.content_size), (True, 2)):
        with pytest.raises(MediaStorageError):
            next(store.iter_verified(item, start=start, end=end))
    with pytest.raises(MediaStorageError):
        next(store.iter_verified(replace(item, storage_key="../outside")))


def test_reader_close_releases_descriptor_and_keeps_private_modes(native):
    store, _, private = native
    item = stage(native, b"a" * (CHUNK_BYTES + 1))
    path = private / item.storage_key
    assert path.stat().st_mode & 0o077 == 0
    before = len(list(Path("/proc/self/fd").iterdir()))
    iterator = store.iter_verified(item)
    next(iterator)
    iterator.close()
    assert len(list(Path("/proc/self/fd").iterdir())) == before
