"""A request refused because its claim stopped being current never reached the wire.

Measured on PostgreSQL (refresh durability, 2026-10-07): parallel presentation
translations reserved their ledger rows, the doctor edited the master, and
reserve_wire_budget refused the remaining ones with ClaimNotCurrentError before
dispatch. The ledger finalised those rows as `provider_error`, an outcome that counts
as a sent and possibly billed request, so the job reported calls that never happened.
"""
from app.features.plan_generation.application.call_ledger import NEVER_SENT_OUTCOMES, _classify_exception
from app.features.plan_generation.infrastructure.call_recorder import ClaimNotCurrentError


def test_a_claim_refusal_is_classified_as_never_sent():
    outcome = _classify_exception(ClaimNotCurrentError("Claim lost before wire budget reservation"))
    assert outcome == "claim_lost"
    assert outcome in NEVER_SENT_OUTCOMES


def test_a_real_provider_failure_still_counts_as_sent():
    assert _classify_exception(RuntimeError("upstream 502")) == "provider_error"
    assert "provider_error" not in NEVER_SENT_OUTCOMES
