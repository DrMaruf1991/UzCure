"""The unit composition seam cannot replace real SQL or grant external access."""
from types import SimpleNamespace

import pytest

from app.features.plan_generation.infrastructure import retrieval_permissions as permissions
from tests.features.plan_generation.jobs.scripted_source_context import patch_scripted_source_context


def _context(db):
    return permissions.worker_source_use(
        db, job_id="synthetic-job", patient_id=7, clinic_id=11,
        worker_attempt=3, session_factory=lambda: None,
    )


def test_scripted_context_cannot_replace_a_query_capable_session(monkeypatch):
    patch_scripted_source_context(monkeypatch)
    with pytest.raises(AssertionError, match="Real sessions"):
        _context(SimpleNamespace(query=lambda *a: None))


def test_scripted_context_preserves_identity_but_cannot_authorize_source_use(monkeypatch):
    original = permissions.worker_source_use
    with monkeypatch.context() as patch:
        patch_scripted_source_context(patch)
        context = _context(object())
        assert (context.context.clinic_id, context.context.patient_id,
                context.context.job_id, context.context.plan_revision, context.worker_attempt) == (
            11, 7, "synthetic-job", 0, 3,
        )
        with pytest.raises(AssertionError, match="must not authorize or consume"):
            context.check(permissions.PUBMED_SEARCH, permissions.ACCESS)
    assert permissions.worker_source_use is original
