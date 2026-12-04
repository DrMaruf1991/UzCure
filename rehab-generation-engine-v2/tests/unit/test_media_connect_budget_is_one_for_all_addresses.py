"""A6 (whole-engine audit 2026-10-13): the video import dialled each checked address with the FULL connect
timeout, so a host resolving to N unreachable addresses held the import N times its budget; the global
download timer cannot interrupt it (no socket exists yet while dialling).

Invariant: one connect budget covers every address tried; each attempt receives only what is left of it,
and the dial stops with a timeout once it is spent."""
import socket

import pytest

from app.features.plan_generation.infrastructure import media_ingestion
from tests._clock import patch_module_clock


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now


def _dial_with(monkeypatch, addresses, budget):
    clock = _Clock()
    given: list[float] = []

    def unreachable(address, timeout, source_address=None):
        given.append(timeout)
        clock.now += timeout  # each attempt waits out what it was given
        raise socket.timeout("timed out")

    patch_module_clock(monkeypatch, media_ingestion, clock.monotonic)
    monkeypatch.setattr(media_ingestion.socket, "create_connection", unreachable)
    connection = media_ingestion._connection("video.example.org", addresses, budget)
    started = clock.now
    with pytest.raises(OSError):
        connection._create_connection(("video.example.org", 443), budget)
    return given, clock.now - started


def test_ten_unreachable_addresses_spend_one_budget_not_ten(monkeypatch):
    addresses = tuple(f"203.0.113.{i}" for i in range(1, 11))
    given, spent = _dial_with(monkeypatch, addresses, 5.0)
    assert spent <= 5.0 + 1e-9
    assert sum(given) <= 5.0 + 1e-9


def test_a_single_address_keeps_its_whole_budget(monkeypatch):
    given, spent = _dial_with(monkeypatch, ("203.0.113.7",), 5.0)
    assert given == [5.0] and spent == 5.0
