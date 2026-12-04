"""Explicit replica identity keeps multi-worker rate-limit budgets stable."""
import os
import socket
from app.core.rate_limit_pg import instance_id


def test_workers_share_the_declared_replica_identity(monkeypatch):
    monkeypatch.setenv("UZCURE_INSTANCE_ID", "staging-api")
    monkeypatch.setattr(os, "getpid", lambda: 11)
    first = instance_id()
    monkeypatch.setattr(os, "getpid", lambda: 22)
    assert instance_id() == first == "staging-api"


def test_undeclared_identity_remains_an_honest_process_fallback(monkeypatch):
    monkeypatch.delenv("UZCURE_INSTANCE_ID", raising=False)
    monkeypatch.setattr(socket, "gethostname", lambda: "local-test")
    monkeypatch.setattr(os, "getpid", lambda: 11)
    assert instance_id() == "local-test:11"
