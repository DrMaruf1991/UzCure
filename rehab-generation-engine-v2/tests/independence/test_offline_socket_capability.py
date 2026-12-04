"""Offline admission distinguishes declared local IPC from network addresses."""
from __future__ import annotations

import json
from pathlib import Path
import socket
import stat
from types import SimpleNamespace

import pytest

from tests import conftest as guard

pytestmark = pytest.mark.expects_refused_connection
UNIX_FAMILY = getattr(socket, "AF_UNIX", 98765)
SOCKET = "/gate-fault/control.sock"
SCOPE = "/gate-tools/pg-fault-scope.json"
TOKEN = "/gate-fault/token"
DECLARED = {
    "RUN_RELEASE_GATES": "1",
    "UZCURE_GATE_PG_FAULT_CAPABILITY": "gate-pg-fault/1",
    "UZCURE_GATE_PG_FAULT_SCOPE": SCOPE,
    "UZCURE_GATE_PG_FAULT_SOCKET": SOCKET,
    "UZCURE_GATE_PG_FAULT_TOKEN": TOKEN,
}


def test_versioned_fault_manifest_has_the_exact_admitted_local_capability():
    path = Path(__file__).parents[1] / "gate-pg-fault-contract.json"
    assert json.loads(path.read_text(encoding="utf-8")) == DECLARED
    assert guard._PG_FAULT_DECLARED == DECLARED


@pytest.mark.parametrize("message", [
    "ERROR worker plan_job_dispatch_failed cause=database_unreachable untraced_since_last=0",
    "ERROR worker plan_job_queue_poll_timed_out after 15.0s - retrying once it returns",
    json.dumps({"logger": "app.features.plan_generation.jobs.worker", "level": "ERROR",
                "message": "plan_job_dispatch_failed cause=database_unreachable untraced_since_last=0"}),
    json.dumps({"logger": "app.features.plan_generation.jobs.worker", "level": "ERROR",
                "message": "plan_job_queue_poll_timed_out after 15.0s - retrying once it returns"}),
])
def test_each_actual_worker_database_failure_event_proves_the_outage(message):
    from tests.gates.test_failure_injection_gate import assert_database_outage_was_observed

    assert_database_outage_was_observed(message)


@pytest.mark.parametrize("message", [
    "",
    "INFO worker plan_job_dispatch_poll queued=0 inflight=0",
    "ERROR unrelated database_unreachable while loading a file",
    "ERROR worker not_plan_job_queue_poll_timed_out after 15.0s",
    json.dumps({"logger": "unrelated", "message": "plan_job_queue_poll_timed_out after 15.0s"}),
    json.dumps({"logger": "app.features.plan_generation.jobs.worker", "message": "healthy",
                "other": "plan_job_queue_poll_timed_out after 15.0s"}),
    '{"message": " plan_job_queue_poll_timed_out after 15.0s ',
])
def test_absent_or_unrelated_events_cannot_prove_a_database_outage(message):
    from tests.gates.test_failure_injection_gate import assert_database_outage_was_observed

    with pytest.raises(AssertionError, match="database outage"):
        assert_database_outage_was_observed(message)


@pytest.fixture(autouse=True)
def unix_family_marker_on_platforms_without_native_unix_sockets(monkeypatch):
    # Unit descriptors never call a native Windows Unix socket. The independent
    # Linux physical-PG probe supplies the actual IPC proof without a platform skip.
    monkeypatch.setattr(socket, "AF_UNIX", UNIX_FAMILY, raising=False)


@pytest.fixture
def transport(monkeypatch):
    connected = []
    # Restore before PostgreSQL's autouse cleanup needs its real connections.
    with monkeypatch.context() as patch:
        patch.setattr(guard, "_REAL_CONNECT", lambda sock, address, *a, **k: connected.append(address))
        yield connected


@pytest.fixture
def capability(monkeypatch):
    for key, value in DECLARED.items():
        monkeypatch.setenv(key, value)
    modes = {SCOPE: stat.S_IFREG | 0o400, TOKEN: stat.S_IFREG | 0o600, SOCKET: stat.S_IFSOCK | 0o600}
    original_path = guard.Path

    class MountedPath:
        def __init__(self, path):
            self.path = path

        def lstat(self):
            if modes.get(self.path) is None:
                raise FileNotFoundError(self.path)
            return SimpleNamespace(st_mode=modes[self.path])

    monkeypatch.setattr(guard, "Path", lambda value: MountedPath(value) if value in modes else original_path(value))
    return modes


@pytest.mark.parametrize("family,address", [
    (socket.AF_INET, (b"203.0.113.9", 443)),
    (socket.AF_INET6, (b"2001:db8::9", 443, 0, 0)),
    (UNIX_FAMILY, b"\x00undeclared-abstract-channel"),
    (UNIX_FAMILY, b"/gate-fault/control.sock"),
    (UNIX_FAMILY, "\x00undeclared-abstract-channel"),
    (UNIX_FAMILY, "/var/run/docker.sock"),
    (-1, ("127.0.0.1", 5432)),
])
def test_unsupported_or_external_addresses_never_reach_a_transport(transport, family, address):
    with pytest.raises(guard.ExternalRequestInTest, match="offline test"):
        guard._guarded_connect(SimpleNamespace(family=family), address)
    assert transport == []
    assert guard._REFUSED


def test_exact_declared_local_fault_socket_is_admitted(capability, transport):
    guard._guarded_connect(SimpleNamespace(family=UNIX_FAMILY), SOCKET)
    assert transport == [SOCKET]


@pytest.mark.parametrize("key", list(DECLARED))
def test_missing_or_changed_declaration_never_admits_the_socket(capability, transport, monkeypatch, key):
    monkeypatch.setenv(key, "wrong")
    with pytest.raises(guard.ExternalRequestInTest):
        guard._guarded_connect(SimpleNamespace(family=UNIX_FAMILY), SOCKET)
    assert transport == []


@pytest.mark.parametrize("path", [SOCKET, SCOPE, TOKEN])
@pytest.mark.parametrize("mode", [None, stat.S_IFDIR | 0o700, stat.S_IFLNK | 0o600])
def test_missing_wrong_type_or_linked_capability_mounts_are_refused(capability, transport, path, mode):
    capability[path] = mode
    with pytest.raises(guard.ExternalRequestInTest):
        guard._guarded_connect(SimpleNamespace(family=UNIX_FAMILY), SOCKET)
    assert transport == []


@pytest.mark.parametrize("path", [SOCKET, TOKEN])
def test_channel_and_token_permissions_cannot_be_broadened(capability, transport, path):
    capability[path] = (stat.S_IFSOCK if path == SOCKET else stat.S_IFREG) | 0o644
    with pytest.raises(guard.ExternalRequestInTest):
        guard._guarded_connect(SimpleNamespace(family=UNIX_FAMILY), SOCKET)
    assert transport == []


@pytest.mark.parametrize("family,address", [
    (socket.AF_INET, ("127.0.0.1", 5432)), (socket.AF_INET, (b"127.0.0.1", 5432)),
    (socket.AF_INET, ("localhost", 5432)), (socket.AF_INET6, ("::1", 5432, 0, 0)),
])
def test_inet_loopback_semantics_are_preserved(transport, family, address):
    guard._guarded_connect(SimpleNamespace(family=family), address)
    assert transport == [address]


def test_explicit_private_test_hostname_allowlist_is_preserved(transport, monkeypatch):
    monkeypatch.setattr(guard, "_ALLOWED_HOSTS", {"test-private-pg"})
    guard._guarded_connect(SimpleNamespace(family=socket.AF_INET), ("test-private-pg", 5432))
    assert transport == [("test-private-pg", 5432)]


@pytest.mark.parametrize("host", ["provider.invalid", b"provider.invalid", b"\xff"])
def test_external_or_invalid_dns_names_are_refused_and_recorded(host):
    with pytest.raises(guard.ExternalRequestInTest):
        guard._guarded_getaddrinfo(host, 443)
    assert guard._REFUSED


def test_swallowing_a_bytes_address_refusal_still_leaves_teardown_evidence(transport):
    try:
        guard._guarded_connect(SimpleNamespace(family=socket.AF_INET), (b"203.0.113.9", 443))
    except guard.ExternalRequestInTest:
        pass
    assert transport == [] and guard._REFUSED


def test_a_swallowed_refusal_still_fails_an_unmarked_test_at_teardown(monkeypatch, transport):
    request = SimpleNamespace(node=SimpleNamespace(get_closest_marker=lambda _: None))
    lifecycle = guard._no_external_network.__wrapped__(monkeypatch, request)
    next(lifecycle)
    try:
        guard._guarded_connect(SimpleNamespace(family=socket.AF_INET), (b"203.0.113.9", 443))
    except guard.ExternalRequestInTest:
        pass
    with pytest.raises(pytest.fail.Exception, match="offline test attempted external connections"):
        next(lifecycle)
