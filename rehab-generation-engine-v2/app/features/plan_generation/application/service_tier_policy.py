"""Pay for the fast service tier only when the generation deadline needs it.

The Fast tier (`service_tier="fast"`, served as "priority") roughly doubles
throughput and is billed at twice the Standard price (`openai_provider`
`_cost_usd`). It was switched on for every candidate stage so that complex
cases fit the product deadline (then 180 s; 240 s per attempt since owner
decision D-1, 2026-10-04). Measured on staging (plan_generation_calls,
2026-09-15 .. 2026-10-01), that is necessary for the author and for a large
verification, but not for the bounded repair and recheck, which answer one to a
few items and start with most of their time still unspent: on the live Cyrillic
case (job 6a63b1c0) the repair started at +105.0 s and the recheck at +108.3 s,
with 75 s and 72 s left, and cost $0.156 at the doubled price.

This module decides, for the stages whose answer size is known before the call
(verify, repair, recheck: the number of claims or rejected paths), whether a
Standard call fits the time this stage may use - the same share of the attempt
the dispatch deadline gives it - with a conservative projection. It never
changes what is sent, only the price tier. The author keeps the Fast tier: its
answer size is not known in advance and it is the largest share of wall time.

All constants are operational measurements, not clinical rules.
"""

from __future__ import annotations

from dataclasses import dataclass

STANDARD = "standard"
FAST = "fast"

# Standard-tier speed and answer size, 90th percentile, staging calls table
# (completed calls; Standard = returned tier "default" or pre-Fast rows):
#   verify   13.4 ms/token, 130.6 output tokens per claim   (n = 71 / 305)
#   repair   16.4 ms/token, 456.8 output tokens per patch   (n = 45 / 195)
#   recheck  14.4 ms/token, 367.6 output tokens per claim   (n = 22 / 153)
_STANDARD_MS_PER_TOKEN = {
    "verify_complete_artifact": 13.4,
    "repair_rejected_artifact_paths": 16.4,
    "recheck_repaired_artifact_paths": 14.4,
}
_OUTPUT_TOKENS_PER_ITEM = {
    "verify_complete_artifact": 130.6,
    "repair_rejected_artifact_paths": 456.8,
    "recheck_repaired_artifact_paths": 367.6,
}
# WHAT THE LATER STAGES ARE OWED IS NOT DECIDED HERE (ledger LM-5 / C3-3).
# This module kept its own table of it - verify 56.8 s (Fast repair p95 23.8 s
# + recheck p95 33.0 s), repair 33.0 s - while the one clock every call is
# actually bound to (dispatch_budget.bind_to_generation_deadline, owner
# decision D-1) gives the verifier everything that remains and the repair half
# of it. Two schedulers disagreed: a verification whose Standard call fit the
# deadline the call itself was given was still bought at the doubled price,
# because 56.8 s were held back for an optional repair that most runs never
# make. The tier now asks the same question the deadline does: does the
# projected Standard call fit what this stage may use
# (dispatch_budget.stage_seconds_available)?
# Standard first-token latency was not recorded before streaming, so no
# Standard call is projected below this floor.
_STANDARD_FLOOR_S = 20.0
_SAFETY_MARGIN_S = 10.0

ADAPTIVE_STAGES = frozenset(_STANDARD_MS_PER_TOKEN)


@dataclass(frozen=True)
class TierDecision:
    tier: str
    projected_standard_s: float | None
    remaining_s: float | None
    reserve_after_s: float
    reason: str

    def as_observation(self) -> dict:
        return {
            "tier": self.tier,
            "projected_standard_s": None
            if self.projected_standard_s is None
            else round(self.projected_standard_s, 1),
            "remaining_s": None if self.remaining_s is None else round(self.remaining_s, 1),
            "reserve_after_s": round(self.reserve_after_s, 1),
            "reason": self.reason,
        }


def projected_standard_seconds(stage: str, answer_items: int) -> float:
    tokens = _OUTPUT_TOKENS_PER_ITEM[stage] * max(int(answer_items), 1)
    return max(_STANDARD_FLOOR_S, tokens * _STANDARD_MS_PER_TOKEN[stage] / 1000.0)


def choose_tier(stage: str | None, answer_items: int | None, remaining_s: float | None) -> TierDecision:
    """Standard when the projected Standard call and the stages after it fit; else Fast.

    Anything the projection cannot see (an unknown stage, answer size or
    deadline) keeps the Fast tier, so the deadline is never put at risk to save
    money.
    """
    from app.features.plan_generation.application.dispatch_budget import stage_reserve_seconds

    reserve = 0.0 if remaining_s is None else stage_reserve_seconds(stage, remaining_s)
    if stage not in ADAPTIVE_STAGES:
        return TierDecision(FAST, None, remaining_s, reserve, "stage answer size not known in advance")
    if not isinstance(answer_items, int) or answer_items <= 0:
        return TierDecision(FAST, None, remaining_s, reserve, "answer size not supplied")
    if remaining_s is None:
        return TierDecision(FAST, None, None, reserve, "no generation deadline bound")
    projected = projected_standard_seconds(stage, answer_items)
    # The same arithmetic as dispatch_budget.stage_seconds_available, which
    # bounds this very call: remaining less what the later stages are owed.
    if projected + reserve + _SAFETY_MARGIN_S <= remaining_s:
        return TierDecision(STANDARD, projected, remaining_s, reserve, "fits the deadline at Standard")
    return TierDecision(FAST, projected, remaining_s, reserve, "Standard would not fit the deadline")
