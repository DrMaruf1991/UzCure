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
# The stages a live request carries (ledger C3-7: the retired-stage table these
# tests were first written against was deleted; the floor rule is the same).
LIVE = (
    ("assess_patient_context", "gpt-5.6-luna", "low"),
    ("author_grounded_rehabilitation_plan", "gpt-5.6-sol", "medium"),
    ("verify_complete_artifact", MODEL, "medium"),
    ("repair_rejected_artifact_paths", MODEL, "medium"),
    ("recheck_repaired_artifact_paths", MODEL, "medium"),
)


def test_the_floor_applies_to_the_ceiling_not_to_the_declared_need():
    # recheck: declared 512 visible, reserved reasoning share 0.65 -> 512 / 0.35
    assert ce.output_ceiling_for(512, "recheck_repaired_artifact_paths", MODEL) == 1463
    # the pre-fix rule (floor the need to 1,024 first): 1,024 / 0.35
    assert ce.output_ceiling_for(512, "recheck_repaired_artifact_paths", MODEL) != 2926


def test_a_tiny_declared_need_still_gets_a_usable_window():
    # 32 visible / 0.35 = 92, below the floor -> the floor wins
    assert ce.output_ceiling_for(32, "recheck_repaired_artifact_paths", MODEL) == ce.MIN_VISIBLE_OUTPUT
    assert ce.output_ceiling_for(0, "assess_patient_context", MODEL) >= ce.MIN_VISIBLE_OUTPUT


@pytest.mark.parametrize(
    "visible,stage,model,effort,expected",
    [
        (12288, "assess_patient_context", "gpt-5.6-luna", "low", 17555),  # 12288 / 0.70
        (16384, "author_grounded_rehabilitation_plan", "gpt-5.6-sol", "medium", 24576),  # / 0.60 -> wire cap
        (10240, "verify_complete_artifact", MODEL, "medium", 17067),  # 10240 / 0.60, rounded up
        (8192, "repair_rejected_artifact_paths", MODEL, "medium", 23406),  # 8192 / 0.35
    ],
)
def test_the_large_stages_are_unchanged_by_the_correction(visible, stage, model, effort, expected):
    assert ce.output_ceiling_for(visible, stage, model, reasoning_effort=effort) == expected


def test_no_stage_can_exceed_the_wire_cap_or_the_model_maximum():
    assert ce.output_ceiling_for(999_999, "repair_rejected_artifact_paths", MODEL) == ce.WIRE_OUTPUT_CAP
    assert ce.output_ceiling_for(999_999, "repair_rejected_artifact_paths", "unknown-model") == 16384


def test_the_runaway_window_is_bounded_by_the_measured_share_for_every_stage():
    """No live stage may be handed more than 1 / (1 - share) of its declared need."""
    for stage, model, effort in LIVE:
        share = ce.reasoning_share_for(stage, model, effort)
        for visible in (512, 2048, 8192):
            ceiling = ce.output_ceiling_for(visible, stage, model, reasoning_effort=effort)
            proportional = -(-visible * 100 // (100 - round(share * 100)))  # ceil
            assert ceiling <= max(proportional, ce.MIN_VISIBLE_OUTPUT), (stage, visible, ceiling)
