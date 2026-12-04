"""The shared invariant behind six separate defects.

Six generation failures this week had six different names — repair_failed,
claim_unverified, dispatch_unresolved, "safety_alerts is empty", the recheck
hold, the passed-over claim — and one shape: SOMETHING THAT JUDGES A CLAIM
DECIDED THE RUN. Each was fixed where it was found, and each time a different
branch of the same class produced the next failure, which is the definition of
a symptom patch.

The invariant, stated once:

    A verification outcome may change the ARTIFACT. It may never set the
    DISPOSITION.

Only two things stop a generation:

  1. layer 1's clinical decision — an evidence-supported acute or unstable
     state, decided from patient evidence before anything is authored;
  2. deterministic validation — the schema, the domain entity, and the
     sections a plan must have, applied to what remains after withholding.

Everything else (a refused claim, an unrepaired claim, a claim the repair
passed over, a claim refused again on recheck) withholds content and lets the
doctor decide. This test reads the source of the verification region and fails
if any of it disposes a run, so the next branch of this class cannot be added
without deleting this test on purpose.
"""

from __future__ import annotations

import re

from app.features.plan_generation.application import candidate_pipeline as cp

SOURCE = open(cp.__file__, encoding="utf-8").read()

# The verification region: from the first verification call in `run` to the
# deterministic validation that follows it.
RUN = SOURCE.split("async def run(")[1]
START = RUN.index("statements = ")
END = RUN.index("validate_plan_body")
VERIFICATION_REGION = RUN[START:END]


def _disposition_writes(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if re.search(r"outcome\.disposition\s*=", line)]


def _failure_writes(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if re.search(r"outcome\.failure\s*=", line)]


def test_no_verification_outcome_sets_the_disposition():
    """A claim's verdict never decides the run."""
    offenders = _disposition_writes(VERIFICATION_REGION)
    assert offenders == [], (
        "a verification branch disposes the run; withhold the claim instead:\n" + "\n".join(offenders)
    )


def test_no_verification_outcome_names_a_run_failure():
    offenders = _failure_writes(VERIFICATION_REGION)
    assert offenders == [], (
        "a verification branch names a run failure; withhold the claim instead:\n" + "\n".join(offenders)
    )


def test_the_repair_failure_kind_has_no_producer_left():
    """REPAIR_FAILED was the name six of those branches used."""
    assert "fp.FailureKind.REPAIR_FAILED" not in VERIFICATION_REGION


def test_withholding_is_what_a_refusal_does():
    """Each refusal path records the claim and its reason."""
    # A repair cannot certify itself. Both an explicit recheck refusal and an
    # omitted verdict withhold the changed content with an attributable reason.
    for marker in ("repair:UNREPAIRED", "repair:PASSED_OVER", "repair:NO_SUCH_LEAF",
                   "recheck:UNSUPPORTED", "recheck:NO_VERDICT"):
        assert marker in SOURCE, f"no path records {marker}"
    for kind in ("unrepaired_claims_withheld", "unverified_claims_withheld"):
        assert kind in SOURCE, f"no finding discloses {kind}"


def test_the_two_things_that_may_stop_a_run_are_still_there():
    """The invariant removes noise, not safety."""
    # 1. the clinical decision, before authoring
    assert "hold_rather_than_spend" in SOURCE
    # 2. deterministic validation of what remains
    assert "validate_plan_body" in SOURCE
    assert "GeneratedPlan.model_validate" in SOURCE
    assert "NON_EMPTY_PLAN_SECTIONS" in SOURCE
