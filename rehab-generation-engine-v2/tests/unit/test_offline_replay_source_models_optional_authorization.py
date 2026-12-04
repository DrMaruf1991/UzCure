"""The private replay may discover absence, but may never use a live source."""
import asyncio

import pytest

from app.features.plan_generation.application.ports import EvidenceQuery
from app.features.plan_generation.infrastructure.candidate_checkpoint import (
    CheckpointEvidenceRetriever,
    evidence_checkpoint_key,
)
from tests.bench.staging_job_replay import StageNotRecorded, _NoLiveSource, _Snapshots


def test_optional_authorization_lookup_is_absent_and_never_a_live_invocation():
    assert getattr(_NoLiveSource(), "authorize_articles", None) is None


def test_a_recorded_evidence_snapshot_replays_without_an_optional_live_capability():
    query = EvidenceQuery("test question", "test", "test")
    # Use the adapter's own key derivation; no query/evidence answer is fabricated at runtime.
    key = evidence_checkpoint_key(query)
    snapshots = _Snapshots({key: {"articles": [], "audit": []}})
    retriever = CheckpointEvidenceRetriever(_NoLiveSource(), snapshots)
    assert asyncio.run(retriever.retrieve(query)) == []


@pytest.mark.parametrize("name", ["retrieve", "pool_for", "vocabulary", "registry_by_need"])
def test_live_source_access_still_refuses(name):
    with pytest.raises(AssertionError, match="replay must not reach a live source"):
        getattr(_NoLiveSource(), name)


def test_a_missing_evidence_snapshot_does_not_enable_live_retrieval():
    retriever = CheckpointEvidenceRetriever(_NoLiveSource(), _Snapshots({}))
    with pytest.raises(AssertionError, match="replay must not reach a live source"):
        asyncio.run(retriever.retrieve(EvidenceQuery("test question", "test", "test")))


def test_snapshot_writes_remain_forbidden():
    with pytest.raises(AssertionError, match="replay must not take a new snapshot"):
        asyncio.run(_Snapshots({}).write("evidence:test", {}))


def test_an_unrecorded_stage_remains_outside_normal_provider_failure_handling():
    assert not issubclass(StageNotRecorded, Exception)
    assert StageNotRecorded("author_grounded_rehabilitation_plan").stage == "author_grounded_rehabilitation_plan"
