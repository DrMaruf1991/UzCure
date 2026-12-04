"""Private native byte storage, not a source-rights or clinical authority.

The invoking repository must admit exact source/byte rights before staging and
recheck them before publishing its DB binding. Call outside DB transactions.
No URL fetching, database access, legal inference, or patient impersonation is
performed here. Immutable descriptors must come from trusted server storage.
"""

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import stat
from uuid import UUID, uuid4

CHUNK_BYTES = 1024 * 1024
_SHA = re.compile(r"[0-9a-f]{64}\Z")
_TYPES = frozenset({"video/mp4", "video/webm"})


class MediaStorageError(ValueError):
    pass


class UnsupportedMediaStoragePlatform(MediaStorageError):
    pass


@dataclass(frozen=True)
class NativeMediaDescriptor:
    object_id: str
    storage_key: str
    content_sha256: str
    content_size: int
    content_type: str
    chunk_bytes: int
    chunk_sha256: tuple[str, ...]

    def validate(self):
        try:
            identity = UUID(self.object_id)
            if str(identity) != self.object_id:
                raise ValueError
        except (ValueError, TypeError, AttributeError) as exc:
            raise MediaStorageError("Invalid native object identity") from exc
        if (
            not isinstance(self.content_sha256, str) or not _SHA.fullmatch(self.content_sha256)
            or type(self.content_size) is not int or self.content_size <= 0
            or self.content_type not in _TYPES or self.chunk_bytes != CHUNK_BYTES
            or not isinstance(self.chunk_sha256, tuple)
            or len(self.chunk_sha256) != (self.content_size + CHUNK_BYTES - 1) // CHUNK_BYTES
            or any(not isinstance(value, str) or not _SHA.fullmatch(value) for value in self.chunk_sha256)
            or self.storage_key != f"objects/{identity.hex}/{self.content_sha256}.bin"
        ):
            raise MediaStorageError("Invalid native object byte identity")


@contextmanager
def _directory(path):
    """Walk every directory through descriptors; never follow a path symlink."""
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        raise MediaStorageError("Absolute non-traversing storage root required")
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in path.parts[1:]:
            next_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        yield fd
    except OSError as exc:
        raise MediaStorageError("Native storage directory unavailable") from exc
    finally:
        os.close(fd)


@contextmanager
def _regular(parent_fd, name, flags=os.O_RDONLY):
    fd = os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise MediaStorageError("Native media must be a regular file")
        yield fd
    finally:
        os.close(fd)


def _read_exact(fd, size):
    data = bytearray()
    while len(data) < size:
        part = os.read(fd, size - len(data))
        if not part:
            raise MediaStorageError("Native media byte identity changed")
        data.extend(part)
    return bytes(data)


class NativeMediaStore:
    def __init__(self, source_root, object_root):
        if os.name != "posix" or not hasattr(os, "O_NOFOLLOW") or os.open not in os.supports_dir_fd:
            raise UnsupportedMediaStoragePlatform("Native media needs POSIX descriptor-relative no-follow IO")
        self.source_root = Path(source_root).absolute()
        self.object_root = Path(object_root).absolute()
        try:
            with _directory(self.source_root), _directory(self.object_root) as root:
                if os.fstat(root).st_mode & 0o077:
                    raise MediaStorageError("Native object root must be private")
                try:
                    os.mkdir("objects", mode=0o700, dir_fd=root)
                except FileExistsError:
                    pass
                os.fsync(root)
            with _directory(self.object_root / "objects") as objects:
                if os.fstat(objects).st_mode & 0o077:
                    raise MediaStorageError("Native objects directory must be private")
        except OSError as exc:
            raise MediaStorageError("Native media storage unavailable") from exc

    def stage_local(self, source_path, *, expected_sha256, expected_size, content_type):
        """Copy admitted local bytes once to an exclusive immutable native key.

        A returned descriptor is not a grant. The caller owns subsequent
        authority recheck and atomic DB registration; failed registration may
        leave an inaccessible orphan requiring explicit maintenance cleanup.
        """
        if (not isinstance(expected_sha256, str) or not _SHA.fullmatch(expected_sha256)
                or type(expected_size) is not int or expected_size <= 0 or content_type not in _TYPES):
            raise MediaStorageError("Exact admitted native byte identity required")
        path = Path(source_path)
        if ".." in path.parts:
            raise MediaStorageError("Native source traversal refused")
        path = path if path.is_absolute() else self.source_root / path
        try:
            path.relative_to(self.source_root)
        except ValueError as exc:
            raise MediaStorageError("Native source is outside its allowed root") from exc
        object_id = uuid4()
        created = False
        complete = False
        try:
            with _directory(path.parent) as parent, _regular(parent, path.name) as source:
                if os.fstat(source).st_size != expected_size:
                    raise MediaStorageError("Native source byte identity differs")
                with _directory(self.object_root / "objects") as objects:
                    os.mkdir(object_id.hex, mode=0o700, dir_fd=objects)
                    created = True
                    os.fsync(objects)
                with _directory(self.object_root / "objects" / object_id.hex) as destination:
                    fd = os.open(".staging", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                 0o600, dir_fd=destination)
                    try:
                        digest = hashlib.sha256()
                        chunks = []
                        remaining = expected_size
                        while remaining:
                            block = _read_exact(source, min(CHUNK_BYTES, remaining))
                            digest.update(block)
                            chunks.append(hashlib.sha256(block).hexdigest())
                            view = memoryview(block)
                            while view:
                                count = os.write(fd, view)
                                if count <= 0:
                                    raise MediaStorageError("Native storage write did not advance")
                                view = view[count:]
                            remaining -= len(block)
                        if os.read(source, 1) or digest.hexdigest() != expected_sha256:
                            raise MediaStorageError("Native source byte identity differs")
                        os.fchmod(fd, 0o400)
                        os.fsync(fd)
                    finally:
                        os.close(fd)
                    name = expected_sha256 + ".bin"
                    os.link(".staging", name, src_dir_fd=destination, dst_dir_fd=destination,
                            follow_symlinks=False)
                    os.unlink(".staging", dir_fd=destination)
                    os.fsync(destination)
                    complete = True
            descriptor = NativeMediaDescriptor(
                str(object_id), f"objects/{object_id.hex}/{name}", expected_sha256,
                expected_size, content_type, CHUNK_BYTES, tuple(chunks),
            )
            descriptor.validate()
            return descriptor
        except OSError as exc:
            raise MediaStorageError("Native media could not be stored safely") from exc
        finally:
            if created and not complete:
                # Only this invocation's exclusively-created UUID directory.
                with _directory(self.object_root / "objects" / object_id.hex) as destination:
                    for name in (".staging", expected_sha256 + ".bin"):
                        try:
                            os.unlink(name, dir_fd=destination)
                        except FileNotFoundError:
                            pass
                with _directory(self.object_root / "objects") as objects:
                    os.rmdir(object_id.hex, dir_fd=objects)

    def iter_verified(self, descriptor, *, start=0, end=None):
        """Yield only byte-verified requested chunks; caller checks rights per yield.

        ``end`` is inclusive. Closing the iterator closes its file descriptors.
        A yielded chunk is bounded to 1 MiB. It is not an authorization cache.
        """
        if not isinstance(descriptor, NativeMediaDescriptor):
            raise MediaStorageError("Trusted native descriptor required")
        descriptor.validate()
        end = descriptor.content_size - 1 if end is None else end
        if (type(start) is not int or type(end) is not int
                or start < 0 or end < start or end >= descriptor.content_size):
            raise MediaStorageError("Invalid native byte range")
        path = self.object_root / descriptor.storage_key
        try:
            with _directory(path.parent) as parent, _regular(parent, path.name) as source:
                if os.fstat(source).st_size != descriptor.content_size:
                    raise MediaStorageError("Native media byte identity changed")
                for index in range(start // CHUNK_BYTES, end // CHUNK_BYTES + 1):
                    if os.fstat(source).st_size != descriptor.content_size:
                        raise MediaStorageError("Native media byte identity changed")
                    offset = index * CHUNK_BYTES
                    length = min(CHUNK_BYTES, descriptor.content_size - offset)
                    os.lseek(source, offset, os.SEEK_SET)
                    block = _read_exact(source, length)
                    if (os.fstat(source).st_size != descriptor.content_size
                            or hashlib.sha256(block).hexdigest() != descriptor.chunk_sha256[index]):
                        raise MediaStorageError("Native media byte identity changed")
                    yield block[max(0, start-offset):min(length, end-offset+1)]
        except OSError as exc:
            raise MediaStorageError("Native media could not be read safely") from exc
