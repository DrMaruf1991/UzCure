"""W8 SSRF: an IPv6 answer that embeds a private IPv4 destination is not a public address.

`public_addresses` admitted any resolver answer whose `ipaddress.is_global` is true. On
CPython 3.12 (the runtime image) two IPv6 forms that carry an IPv4 destination report
`is_global=True` even when the embedded IPv4 address is loopback, private or link-local:

- IPv4-compatible `::a.b.c.d` (deprecated, RFC 4291 section 2.5.5.1), e.g. `::127.0.0.1`;
- the NAT64 well-known prefix `64:ff9b::/96` (RFC 6052), e.g. `64:ff9b::a9fe:a9fe`, which a
  NAT64 gateway translates to 169.254.169.254 (cloud metadata).

A hostname under an attacker's control can answer AAAA with such an address. The rule is
that the destination actually reached must be public, so the embedded IPv4 address is
judged, not the IPv6 wrapper.
"""

import pytest

from app.features.plan_generation.infrastructure import media_ingestion as ingest


def _answers(monkeypatch, *ips):
    monkeypatch.setattr(
        ingest.socket,
        "getaddrinfo",
        lambda *a, **k: [(None, None, None, None, (ip, 443, 0, 0)) for ip in ips],
    )


@pytest.mark.parametrize(
    "ip",
    [
        "::127.0.0.1",  # IPv4-compatible loopback
        "::a9fe:a9fe",  # IPv4-compatible 169.254.169.254
        "::10.0.0.1",  # IPv4-compatible private
        "::8.8.8.8",  # IPv4-compatible is deprecated and never a legitimate answer
        "64:ff9b::7f00:1",  # NAT64 -> 127.0.0.1
        "64:ff9b::a9fe:a9fe",  # NAT64 -> 169.254.169.254
        "64:ff9b::a00:1",  # NAT64 -> 10.0.0.1
        "64:ff9b::c0a8:101",  # NAT64 -> 192.168.1.1
        "::ffff:a9fe:a9fe",  # IPv4-mapped metadata (already refused; kept as a guard)
        "2002:a9fe:a9fe::1",  # 6to4 of metadata (already refused; kept as a guard)
    ],
)
def test_ipv6_answer_embedding_a_non_public_ipv4_is_refused(monkeypatch, ip):
    _answers(monkeypatch, ip)
    with pytest.raises(ingest.MediaImportError):
        ingest.public_addresses("video.example")


@pytest.mark.parametrize("ip", ["::127.0.0.1", "64:ff9b::a9fe:a9fe"])
def test_one_embedded_private_answer_among_public_ones_fails_closed(monkeypatch, ip):
    _answers(monkeypatch, "8.8.8.8", "2a00:1450:4001:80b::200e", ip)
    with pytest.raises(ingest.MediaImportError):
        ingest.public_addresses("video.example")


@pytest.mark.parametrize(
    "ip",
    [
        "8.8.8.8",
        "2a00:1450:4001:80b::200e",
        "64:ff9b::808:808",  # NAT64 to a public IPv4 address stays reachable
    ],
)
def test_public_answers_remain_admitted(monkeypatch, ip):
    _answers(monkeypatch, ip)
    assert ingest.public_addresses("video.example") == [ip]
