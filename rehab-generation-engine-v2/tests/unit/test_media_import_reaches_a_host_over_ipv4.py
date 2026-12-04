"""C5-10: the video importer reaches a host whose IPv6 address cannot be dialled.

`public_addresses` sorted the resolver answers as text and `import_video` dialled only the
first one, so a host whose IPv6 address sorted before its IPv4 address ("2a00:..." < "34....")
was reached over IPv6 alone; on a server without an IPv6 route the doctor's Add Video import
failed as "could not be downloaded". IPv4 is tried first and every checked address is tried.
"""

import errno

import pytest

from app.features.plan_generation.infrastructure import media_ingestion as ingest

IPV6, IPV4 = "2a00:1450:4001:80b::200e", "34.107.221.82"


@pytest.fixture
def ipv6_unroutable(monkeypatch):
    monkeypatch.setattr(ingest.socket, "getaddrinfo", lambda *a, **k: [
        (None, None, None, None, (IPV6, 443, 0, 0)),
        (None, None, None, None, (IPV4, 443)),
    ])
    dialled = []

    def create(address, timeout=None, source_address=None):
        dialled.append(address[0])
        if ":" in address[0]:
            raise OSError(errno.ENETUNREACH, "Network is unreachable")
        return object()

    monkeypatch.setattr(ingest.socket, "create_connection", create)
    return dialled


def test_ipv4_is_offered_first(ipv6_unroutable):
    assert ingest.public_addresses("video.example") == [IPV4, IPV6]


def test_the_connection_reaches_the_host_through_a_checked_address(ipv6_unroutable):
    connection = ingest._connection("video.example", ingest.public_addresses("video.example"), 3)
    assert connection._create_connection(("video.example", 443), timeout=3) is not None
    assert ipv6_unroutable == [IPV4]


def test_every_checked_address_is_tried_before_the_import_fails(ipv6_unroutable, monkeypatch):
    connection = ingest._connection("video.example", [IPV6, IPV4], 3)
    assert connection._create_connection(("video.example", 443), timeout=3) is not None
    assert ipv6_unroutable == [IPV6, IPV4]
    monkeypatch.setattr(ingest.socket, "create_connection", lambda *a, **k: (_ for _ in ()).throw(OSError("down")))
    with pytest.raises(OSError):
        ingest._connection("video.example", [IPV6, IPV4], 3)._create_connection(("x", 443), timeout=3)
