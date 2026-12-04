"""Explicit synthetic evidence review in a real, thread-capable ORM store."""

from contextlib import contextmanager
import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from app.db.rls_session import set_current_user, reset_current_user
from app.features.plan_generation.infrastructure.retrieval_permissions import evidence_identity
from tests.unit import test_source_permission_repository as persistence
from tests.unit.test_retrieval_permission_consumers import grant_identity, source_use


@pytest.fixture
def retrieval_authority_store(monkeypatch):
    monkeypatch.setattr(persistence, "create_engine", lambda *_: create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    ))
    yield from persistence.store.__wrapped__()


@contextmanager
def reviewed_evidence(store, records):
    db, repo = store
    token = set_current_user(1)
    try:
        for record in records:
            identity, content = evidence_identity(record)
            grant_identity(db, repo, identity, content)
    finally:
        reset_current_user(token)
    token = set_current_user(2)
    try:
        yield source_use(db)
    finally:
        reset_current_user(token)


@pytest.fixture
def reviewed_pubmed_transport(retrieval_authority_store):
    """Explicit actual operation grant for transport/parser regression fixtures."""
    from threading import Lock
    from app.features.plan_generation.infrastructure.retrieval_permissions import (
        PUBMED_SEARCH, PlanSourceUse, source_network_scope,
    )
    db, repo = retrieval_authority_store
    token = set_current_user(1)
    try:
        grant_identity(db, repo, PUBMED_SEARCH)
    finally:
        reset_current_user(token)
    original = source_use(db)
    lock = Lock()  # SQLite fixture's one connection; production uses PG dataset locks.
    @contextmanager
    def factory():
        with lock, original.session_factory() as session:
            yield session
    authority = PlanSourceUse(original.context, factory)
    token = set_current_user(2)
    try:
        with source_network_scope(authority, PUBMED_SEARCH):
            yield authority
    finally:
        reset_current_user(token)
