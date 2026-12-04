"""OM-6: an ordinary retry reads the registry as it is now, never the failed attempt's snapshot.

`reset_for_retry` (the checkpoint a doctor's Retry resumes from) kept every `registry:*` snapshot
(the catalogue pool offered to Call 2 and the vocabulary). The registry is in no prompt or contract
hash, so a registry correction made after the failure -- a fixed instruction, a deactivated row --
was bypassed: CheckpointExerciseRepo.pool_for/vocabulary replayed the old rows. A CONTRACT_CHANGED
retry already dropped them (26433fa). Now every retry does; completed calls whose request is unchanged
still replay by prompt hash, so an unchanged catalogue costs nothing.
"""
from __future__ import annotations

import pytest

from app.features.plan_generation.infrastructure.candidate_checkpoint import reset_for_retry


def _document():
    return {
        "entries": {
            "llm:assess_patient_context:aaa": {"state": "complete", "attempts": 1},
            "evidence:bbb": {"state": "complete"},
            "registry:pool:ccc": {"rows": [{"id": "ex-1", "instructions": "old text"}]},
            "registry:vocabulary": {"terms": ["balance"]},
            "llm:author_grounded_rehabilitation_plan:ddd": {"state": "complete", "attempts": 1},
        }
    }


@pytest.mark.parametrize(
    "code, step",
    [
        ("PROVIDER_TIMEOUT", "author"),  # a runtime failure that resets no call
        ("CANDIDATE_TECHNICAL_FAILURE:registry_binding_missing", "bind_demonstrations"),
        ("CANDIDATE_TECHNICAL_FAILURE:evidence_unavailable", "author"),
    ],
)
def test_every_retry_drops_the_registry_snapshots(code, step):
    document, _resets, _start = reset_for_retry(_document(), error_code=code, progress_step=step)
    assert not [key for key in document["entries"] if key.startswith("registry:")]
    assert "llm:assess_patient_context:aaa" in document["entries"]  # call 1 still replays free


def test_an_unknown_dispatch_keeps_the_checkpoint_unchanged():
    """A pending dispatch keeps everything: re-reading the catalogue could change Call 2's request
    beside a possibly in-flight one (C5)."""
    pending = _document()
    pending["entries"]["llm:author_grounded_rehabilitation_plan:ddd"] = {"state": "pending"}
    document, resets, start = reset_for_retry(pending, error_code="PROVIDER_TIMEOUT", progress_step="author")
    assert document["entries"] == pending["entries"] and resets == [] and start is None
