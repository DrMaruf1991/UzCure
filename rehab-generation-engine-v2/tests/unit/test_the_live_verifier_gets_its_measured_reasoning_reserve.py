"""C3-5: the live verifier is sized from its own measured reasoning share.

Every REASONING_SHARE_PRIOR key names a retired stage, so verify fell back to
the legacy 65% and was handed visible / 0.35: a 29,258-token wire ceiling for
a 10,240 need. Staging 2026-10-04 (21 Terra verify calls, medium effort):
reasoning max 31.1% of output, largest total output 9,019 tokens.
"""
from app.features.plan_generation.application import context_estimator as ce


def test_verify_reserves_its_measured_share_not_the_legacy_fallback():
    assert ce.reasoning_share_for("verify_complete_artifact", "gpt-5.6-terra", "medium") == 0.40
    ceiling = ce.output_ceiling_for(
        10240, "verify_complete_artifact", "gpt-5.6-terra", wire_cap=128_000, reasoning_effort="medium"
    )
    assert ceiling == 17067
    assert ceiling > 9019  # still room above the largest measured verify output


def test_repair_and_recheck_keep_the_reserve_their_measurement_needs():
    for stage in ("repair_rejected_artifact_paths", "recheck_repaired_artifact_paths"):
        assert ce.reasoning_share_for(stage, "gpt-5.6-terra", "medium") == 0.65


def test_an_unmeasured_verifier_route_keeps_the_conservative_reserve():
    assert ce.reasoning_share_for("verify_complete_artifact", "gpt-5.6-terra", "high") == 0.65
    assert ce.reasoning_share_for("verify_complete_artifact", "gpt-5.6-sol", "medium") == 0.65
