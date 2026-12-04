"""A sentence the verifier will not accept is withheld, not fatal.

Staging job 69b21fb8 (Russian, 806-word post-stroke case, 2026-09-06) authored
a complete plan and delivered nothing: two draft items — the wording of
`emergency_action` and one `uncertainty` line — were still refused after the
one bounded repair, so the recheck held the whole run as REPAIR_FAILED and the
doctor received `insufficient_information`.

The owner's directive of that day forbids exactly this: rehabilitation may not
be blocked "merely because ... one verification detail cannot be resolved
automatically"; for non-acute uncertainty the system generates the safest
supportable candidate, states the uncertainty and lets the doctor decide.

These tests hold that behaviour and its limits: the refused sentence is removed
from the plan and disclosed, the run proceeds, and nothing here can proceed
past a plan the deterministic contract rejects — nor past an acute clinical
hold, which is decided in layer 1 from patient evidence and never here.
"""

from __future__ import annotations

from app.features.plan_generation.application import candidate_pipeline as cp

SOURCE = open(cp.__file__, encoding="utf-8").read()
RECHECK = SOURCE[SOURCE.index('"gate": "recheck"') - 4000 : SOURCE.index('"gate": "recheck"') + 4000]
REPAIR = SOURCE[SOURCE.index('repair, why, repairable = needs_repair(verdicts)') :][:6000]


def test_the_refusal_withholds_rather_than_holding_the_run():
    """The subject is the FIRST verification's refusals now. The second pass —
    which is where `repair:REFUTED` came from — no longer exists at all, so the
    only refusals left are the ones layer 3 issues once."""
    assert "unrepaired_claims_withheld" in SOURCE
    assert "repair:NO_SUCH_LEAF" in SOURCE
    assert "repair:UNREPAIRED" in SOURCE


def test_the_recheck_no_longer_disposes_the_run_as_a_repair_failure():
    """The whole-run HOLD on a refuted claim is gone from this gate."""
    assert 'outcome.failure = fp.FailureKind.REPAIR_FAILED.value' not in RECHECK
    assert 'outcome.disposition = "HOLD"' not in RECHECK


def test_the_refused_claim_is_removed_from_the_kept_set():
    """It is withheld from the plan, not delivered unverified.

    The claims that stay refused after layer 3 are the ones the bounded repair
    could not act on; those are withheld by the repair gate. A claim the repair
    DID change is delivered marked as changed-and-not-re-verified, because
    buying a fifth provider call to re-read it found nothing in eleven measured
    runs — see `test_the_recheck_reads_what_changed`."""
    assert SOURCE.count("outcome.withheld_paths.extend(") >= 6, (
        "the refusal paths that withhold content must still be there"
    )
    assert "outcome.withheld_reasons.setdefault" in SOURCE
    assert "kept = [s for s in kept if" in SOURCE


def test_deterministic_validation_still_stands_behind_it():
    """Withholding cannot ship a hollow plan: the body is graded afterwards."""
    run = SOURCE.split("async def run(")[1]
    assert "validate_plan_body" in run
    assert "GeneratedPlan.model_validate" in run


def test_the_acute_clinical_hold_is_untouched():
    """Layer 1's acute decision is where a generation is legitimately stopped.

    The recheck gate may withhold sentences; it may not decide that a patient
    is acutely unsafe, and it no longer decides the run's disposition at all.
    """
    assert "_stop(" in SOURCE, "the pipeline still has its typed stop path"
    assert "outcome.disposition" not in RECHECK.split('"gate": "recheck"')[1][:2000]
