"""Bounded native delivery under fresh server authority for every byte chunk.

The caller owns authentication and the short, released database transaction in
``authorize``. It returns the current immutable descriptor after checking the
actual principal, source rights and clinical binding. No admission is cached.
This iterator is shared by catalogue and plan routes; it creates no authority.
"""

from app.core.managed_media_storage import CHUNK_BYTES, NativeMediaDescriptor


def verified_delivery(store, descriptor, authorize, *, start, end):
    if not isinstance(descriptor, NativeMediaDescriptor):
        raise ValueError("Server native descriptor required")
    descriptor.validate()
    if (type(start) is not int or type(end) is not int
            or start < 0 or end < start or end >= descriptor.content_size):
        raise ValueError("Invalid native delivery range")
    remaining = end - start + 1
    chunks = store.iter_verified(descriptor, start=start, end=end)
    try:
        while remaining:
            if authorize() != descriptor:
                raise PermissionError("Current native binding identity differs")
            try:
                chunk = next(chunks)
            except StopIteration as exc:
                raise ValueError("Native delivery ended before the admitted range") from exc
            if not isinstance(chunk, bytes) or not 0 < len(chunk) <= min(CHUNK_BYTES, remaining):
                raise ValueError("Native delivery chunk exceeds its admitted range")
            # Storage IO holds no authority transaction. Time and current
            # rights can change during that read; re-admit before emitting.
            if authorize() != descriptor:
                raise PermissionError("Current native binding identity differs")
            remaining -= len(chunk)
            yield chunk
    finally:
        chunks.close()
