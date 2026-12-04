"""A stage's runaway window must be proportional to what it actually emits.

MEASURED FAILURE. Staging, build abaf766, four same-case runs. Every
`registry_targeting` call: routing_tier economy, effort low, declared visible
budget 512, deadline 60 s. Three of the four completed with 205, 282 and 232
total output tokens (reasoning 133-211, so ~70-90 visible). The fourth burned
5,121 output tokens in 35 seconds and never emitted the tool call:

    stage                | outcome   | max_output_tokens | output_tokens | latency
    registry_targeting   | truncated | 512               | 5121          | 35073 ms
    registry_targeting   | completed | 512               |  232          |  3288 ms
    registry_targeting   | completed | 512               |  282          |  3215 ms
    registry_targeting   | completed | 512               |  205          |  2941 ms

5,121 is exactly the ceiling the estimator granted: the minimum-visible floor
raised the declared 512 to 1,024, and 1,024 / (1 - 0.80) = 5,120. So a stage
whose measured need is ~250 tokens was handed a twenty-times-larger window to
loop in, and used all of it.

ROOT. The floor was applied to the NEED and then multiplied by the reasoning
divisor, which inflates every small stage. A floor belongs on the CEILING —
"no call gets an unusably small window" — not on the stage's declared need.
After the fix the same stage gets 512 / 0.20 = 2,560: still ten times its
measured output, half the runaway window, and the truncation is reached in half
the time and half the spend.
"""
from __future__ import annotations

import pytest

from app.features.plan_generation.application import context_estimator as ce

MODEL = "gpt-5.6-terra"


def test_the_floor_applies_to_the_ceiling_not_to_the_declared_need():
    # registry_targeting: declared 512 visible, measured reasoning share 0.80
    assert ce.output_ceiling_for(512, "registry_targeting", MODEL) == 2560
    # the pre-fix value, which the live truncation reached exactly
    assert ce.output_ceiling_for(512, "registry_targeting", MODEL) != 5120


def test_a_tiny_declared_need_still_gets_a_usable_window():
    # 32 visible / 0.80 share = 160, below the floor -> the floor wins
    assert ce.output_ceiling_for(32, "registry_targeting", MODEL) == ce.MIN_VISIBLE_OUTPUT
    assert ce.output_ceiling_for(0, "complexity_profile", MODEL) >= ce.MIN_VISIBLE_OUTPUT


@pytest.mark.parametrize(
    "visible,stage,expected",
    [
        (4096, "claim_verification", 16384),   # 4096 / 0.25
        (10240, "claim_grounding", 21334),     # 10240 / 0.48, rounded up
        (12288, "plan_generation", 24576),     # 12288 / 0.45 = 27307 -> wire cap
        (8192, "clinical_interpretation", 21006),  # 8192 / 0.39
    ],
)
def test_the_large_stages_are_unchanged_by_the_correction(visible, stage, expected):
    assert ce.output_ceiling_for(visible, stage, MODEL) == expected


def test_no_stage_can_exceed_the_wire_cap_or_the_model_maximum():
    assert ce.output_ceiling_for(999_999, "claim_grounding", MODEL) == ce.WIRE_OUTPUT_CAP
    assert ce.output_ceiling_for(999_999, "claim_grounding", "unknown-model") == 16384


def test_the_runaway_window_is_bounded_by_the_measured_share_for_every_stage():
    """No stage may be handed more than 1 / (1 - share) of its declared need."""
    for stage, share in ce.REASONING_SHARE_PRIOR.items():
        for visible in (512, 2048, 8192):
            ceiling = ce.output_ceiling_for(visible, stage, MODEL)
            proportional = -(-visible // (1 - share))  # ceil
            assert ceiling <= max(proportional, ce.MIN_VISIBLE_OUTPUT), (stage, visible, ceiling)
