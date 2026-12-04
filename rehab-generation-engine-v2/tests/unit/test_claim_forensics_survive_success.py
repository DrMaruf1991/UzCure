"""A successful generation must record WHY its first attempt was rejected (RC-48).

MEASURED LIVE, 2026-08-31, jobs 8e2a8ab03f0f469cbfeba44796ba3278 and
c19d9b7b608d4b39b014cc308e8c4b0c -- both succeeded, and BOTH show:

    claim_verification          calls = 2
    claim_grounding_correction  ran

Every observed success pays for a correction round: an extra verification call
plus the correction itself, roughly $0.35-0.40 of a $1.53 plan. The external
audit reported the same pattern ("every observed success requires correction")
but could not explain it, and neither could I -- because the evidence is thrown
away on exactly the runs that exhibit it.

ROOT, traced with line numbers:

  * clinical_safety_interpreter.py:2288 and :1269 build a per-attempt
    `forensic_trace` -- which paths attempt 0 got rejected on, and why.
  * claim_provenance.py:649 states these diagnostics are deliberately PHI-free:
    "Explain a failed verifier response without retaining any clinical text."
  * clinical_safety_interpreter.py:1269-1276 attaches them to a diagnostic that
    is RAISED -- the failure branch only.
  * The success block at :1282-1285 assigns claim_provenance,
    withheld_claim_units, uncovered_obligations and
    nonblocking_clinical_warnings -- and omits the forensics entirely.
  * worker.py:630-641 persists a forensic trace only inside `except
    DomainError`.

So the record survives when a generation FAILS and is discarded when it
SUCCEEDS. The correction loop cannot be removed by anyone who cannot first see
what the first pass got wrong. This is the same write-only class as RC-46.

Fix follows the module's own established pattern: an `exclude=True`
escalation-only field, assigned beside the other three, lifted into safety
metadata. Nothing new is invented and no clinical text is retained.
"""

from __future__ import annotations

import inspect


def test_that_summary_reaches_the_job_meta() -> None:
    """safety_meta is carried into __meta by the worker, so the summary is
    readable on the job rather than only computed."""
    from app.features.plan_generation.jobs import worker

    src = inspect.getsource(worker)
    assert '"safety": outcome.safety_meta' in src
