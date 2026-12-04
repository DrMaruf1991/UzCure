"""EV-4 / EV-5 / C1-1: the three failed staging jobs of 2026-10-04, replayed.

Opt-in: STAGING_FAILED_JOB_RECORDINGS names the read-only extraction (kept
outside the repository; it carries the synthetic case text). Every provider
stage answers with the job's own recorded response and the registry/evidence
from the job's own checkpoint snapshots; nothing reaches a network.

- aa715cc2 (en stroke): 3 REQUIRED questions, 13 article rows for two of them,
  0 for the third. Stopped after Call 1 with EVIDENCE_NOT_FOUND.
- df81cf0a (uz-Cyrl TBI): 2 REQUIRED questions, 8 articles for one, the other
  screened to 0. Same stop.
- a0ec0a4d (en humerus): 3 paid calls, the only blocking coverage row was a
  claim the verifier had already withheld. Stopped with evidence_unavailable.
"""
import os

import pytest

from tests.bench.staging_job_replay import load, replay

RECORDINGS = os.getenv("STAGING_FAILED_JOB_RECORDINGS")
pytestmark = pytest.mark.skipif(not RECORDINGS, reason="staging replay recordings not supplied")

AUTHOR = "author_grounded_rehabilitation_plan"


@pytest.mark.parametrize("job,missing", [
    ("aa715cc2", "post_stroke_spasticity_rehabilitation"),
    ("df81cf0a", "tbi_neurorehabilitation_cognitive_balance"),
])
def test_one_unanswered_required_question_does_not_stop_authoring(job, missing):
    outcome, calls, stopped = replay(load(RECORDINGS, job))
    # The job never authored, so no author answer exists: reaching the author
    # stage is the proof the run continued past the evidence gap.
    assert AUTHOR in calls, (calls, outcome and outcome.findings)
    assert stopped == AUTHOR


def test_a_withheld_row_does_not_discard_the_verified_plan():
    outcome, calls, stopped = replay(load(RECORDINGS, "a0ec0a4d"))
    assert stopped is None
    assert calls == ["assess_patient_context", AUTHOR, "verify_complete_artifact"]
    assert outcome.disposition == "PROCEED", [f for f in outcome.findings if f.get("outcome") == "STOP"]
    assert outcome.artifact["approval_state"] == "AWAITING_DOCTOR_REVIEW"
    # The withheld exercise stays out of the delivered body.
    assert "phases.0.exercises.0" in outcome.withheld_paths
    graph = outcome.artifact["recommendation_coverage"]
    need = next(r for r in graph["intake_requirements"]
                if r["query_id"] == "proximal_humerus_fracture_rehabilitation")
    # The refused row is recorded as withheld, and it decides nothing twice.
    assert need["withheld_requirement_ids"]
    assert not need["doctor_decision_required"], need
    assert not any(f.get("outcome") == "STOP" for f in outcome.findings)
