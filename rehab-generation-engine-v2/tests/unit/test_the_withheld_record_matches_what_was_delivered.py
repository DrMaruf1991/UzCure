"""The withheld record says exactly what left the plan.

LEDGER DB-3 (26765d4e, 8920ff70, 2104499e, a884ecb1): the audit trail said
"withheld" for paths whose content was delivered. On these four recorded jobs
the withheld path is the author's own sentence the author marked UNSUPPORTED
(admission:AUTHOR_WITHHELD); the plan item at that path stands on its own
verified leaf. The record must keep the two apart: content_authority and the job
record (withheld_statement_paths) name it a withheld STATEMENT, never content, every withheld content path is
absent from the delivered plan, and no finding names a statement-only withhold
as content removed from the plan. Replayed on the recorded staging jobs
(protected corpus; skipped without it).
"""

from __future__ import annotations

import pytest

from tests.replay.staging_corpus import load_corpus, replay

_JOBS = {job.short: job for job in load_corpus()}
_CASES = ["26765d4e", "8920ff70", "2104499e", "a884ecb1"]


@pytest.mark.skipif(not _JOBS, reason="protected staging replay corpus not supplied")
@pytest.mark.parametrize("short", _CASES)
def test_a_statement_withhold_is_never_recorded_as_withheld_content(short):
    outcome = replay(_JOBS[short]).outcome
    assert outcome.artifact is not None
    gate = next(g for g in outcome.gates if g.get("gate") == "content_authority")
    content = set(gate["withheld_content_paths"])
    statements = set(gate["withheld_statement_paths"])
    assert statements, "the recorded job withheld an author statement"
    assert set(outcome.withheld_paths) == content | statements
    # The job record names the statement withholds, so "withheld" is never
    # read as content the patient does not see.
    from app.features.plan_generation.application.candidate_runner import candidate_safety_meta

    assert set(outcome.withheld_statement_paths) == statements
    assert set(candidate_safety_meta(outcome)["withheld_statement_paths"]) == statements
    assert not (content & statements)
    removed_language = ("withheld from the plan", "were withheld:")
    for finding in outcome.findings:
        named = set(finding.get("paths") or []) & statements
        if named:
            assert not any(text in str(finding.get("detail") or "") for text in removed_language), finding
