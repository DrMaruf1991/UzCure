"""Delivery must re-admit current authority and identity before every chunk."""

import pytest

from app.core.managed_media_storage import NativeMediaDescriptor
from app.features.plan_generation.infrastructure.native_media_delivery import verified_delivery


DESCRIPTOR = NativeMediaDescriptor(
    "00000000-0000-0000-0000-000000000001",
    "objects/00000000000000000000000000000001/" + "a" * 64 + ".bin",
    "a" * 64, 3, "video/mp4", 1048576, ("b" * 64,),
)


class Store:
    def __init__(self):
        self.reads = 0
        self.closed = False

    def iter_verified(self, descriptor, *, start, end):
        assert descriptor == DESCRIPTOR
        try:
            for chunk in (b"a", b"b", b"c"):
                self.reads += 1
                yield chunk
        finally:
            self.closed = True


def test_authority_revocation_stops_before_reading_next_chunk():
    store = Store()
    calls = 0

    def authorize():
        nonlocal calls
        calls += 1
        if calls == 3:
            raise PermissionError("revoked")
        return DESCRIPTOR

    stream = verified_delivery(store, DESCRIPTOR, authorize, start=0, end=2)
    assert next(stream) == b"a"
    with pytest.raises(PermissionError, match="revoked"):
        next(stream)
    assert store.reads == 1
    assert store.closed


def test_changed_binding_is_not_delivered_using_old_identity():
    store = Store()
    stream = verified_delivery(store, DESCRIPTOR, lambda: None, start=0, end=2)
    with pytest.raises(PermissionError, match="identity"):
        next(stream)
    assert store.reads == 0


def test_close_releases_storage_iterator():
    store = Store()
    stream = verified_delivery(store, DESCRIPTOR, lambda: DESCRIPTOR, start=0, end=2)
    assert next(stream) == b"a"
    stream.close()
    assert store.closed


def test_exact_delivery_rechecks_without_extra_final_read():
    store = Store()
    admissions = []

    def authorize():
        admissions.append(store.reads)
        return DESCRIPTOR

    assert b"".join(verified_delivery(store, DESCRIPTOR, authorize, start=0, end=2)) == b"abc"
    assert admissions == [0, 1, 1, 2, 2, 3]
    assert store.closed


def test_out_of_bounds_range_is_refused_before_storage_read():
    store = Store()
    stream = verified_delivery(store, DESCRIPTOR, lambda: DESCRIPTOR, start=0, end=3)
    with pytest.raises(ValueError, match="range"):
        next(stream)
    assert store.reads == 0


def test_authority_expiring_during_storage_read_is_checked_before_yield():
    allowed = True

    class ExpiringStore:
        def iter_verified(self, descriptor, *, start, end):
            nonlocal allowed
            allowed = False
            yield b"abc"

    def authorize():
        if not allowed:
            raise PermissionError("expired during read")
        return DESCRIPTOR

    with pytest.raises(PermissionError, match="expired during read"):
        next(verified_delivery(ExpiringStore(), DESCRIPTOR, authorize, start=0, end=2))


@pytest.mark.parametrize("chunks", [(b"a",), (b"abcd",), (b"",)])
def test_invalid_storage_delivery_cannot_claim_the_admitted_length(chunks):
    class InvalidStore:
        def iter_verified(self, descriptor, *, start, end):
            yield from chunks

    with pytest.raises(ValueError, match="admitted range"):
        b"".join(verified_delivery(InvalidStore(), DESCRIPTOR, lambda: DESCRIPTOR, start=0, end=2))
