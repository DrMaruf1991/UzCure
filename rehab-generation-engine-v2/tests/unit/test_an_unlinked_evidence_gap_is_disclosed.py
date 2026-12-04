"""A delivered item the verifier placed in an evidence gap is disclosed even
when no assessed need claims it.

LEDGER OM-52 (deep-1, measured on 98889e1b): build_coverage judges gaps only
through intake needs; a delivered row in CLINICAL_EVIDENCE_GAP with no
associated need id was in no need's list, so the plan delivered that exercise
with no finding and no approval gate (fail open). Replayed on the recorded
staging job (protected corpus; skipped without it).
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application.pipeline.assessment import EVIDENCE_GAP_FINDINGS
from app.features.plan_generation.application.review_localization import finding_detail
from tests.replay.staging_corpus import load_corpus, replay

_JOBS = {job.short: job for job in load_corpus()}


@pytest.mark.skipif("98889e1b" not in _JOBS, reason="protected staging replay corpus not supplied")
def test_the_recorded_unlinked_gap_exercise_is_disclosed_and_gates_approval():
    outcome = replay(_JOBS["98889e1b"]).outcome
    assert outcome.artifact is not None
    found = [f for f in outcome.findings if f.get("kind") == "unlinked_evidence_gap"]
    assert found and "phases.0.exercises.0" in found[0]["paths"]
    assert found[0]["outcome"] == "DOCTOR_ATTENTION"
    assert "unlinked_evidence_gap" in EVIDENCE_GAP_FINDINGS
    for language in ("en", "ru", "uz", "uz-cyrl"):
        assert finding_detail(found[0], language)
