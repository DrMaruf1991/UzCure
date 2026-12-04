"""A withheld leaf never erases the supported content around it (one delivery path, R-W7-1).

Candidate04 (2026-10-09): verification SUPPORTED the diagnosis "rehabilitation after joint surgery" and refused other
claims; the doctor received an empty draft and the supported diagnosis was gone. Staging 3ca82bca (2026-10-14): one
withheld phase goal made the whole plan "structural" and sent it down a second delivery path that dropped its videos
and exercise drafts. The invariant, checked for EVERY verifiable leaf of the delivered schema: withholding that leaf
alone leaves a body the deliverable check accepts (what the doctor must write is gated at approval, never a stop), and
every other leaf is kept. A future required field graded "structural" when withheld fails here.
"""
import pytest

from app.features.plan_generation.application.pipeline.claim_paths import consequential_plan_leaves
from app.features.plan_generation.application.pipeline.plan_body import (
    DELIVERED_UNVERIFIED_LEAVES,
    prune_plan,
    validate_plan_body,
)
from tests.bench.candidate_hooks import delivered_plan

PLAN = delivered_plan([None])
LEAVES = sorted(set(consequential_plan_leaves(PLAN, include_empty=True)) - set(DELIVERED_UNVERIFIED_LEAVES))


def _get(body, path):
    for key in path.split("."):
        body = body[int(key)] if isinstance(body, list) else body[key]
    return body


def test_the_fixture_plan_has_leaves_to_check():
    assert "plan_metadata.diagnosis_short" in LEAVES and "phases.0.goal" in LEAVES and len(LEAVES) >= 20


@pytest.mark.parametrize("withheld", LEAVES)
def test_withholding_one_leaf_leaves_a_deliverable_body_and_every_other_leaf(withheld):
    body = prune_plan(PLAN, {withheld})
    if not body.get("phases"):
        pytest.skip("withholding this leaf removes the only phase: no plan remains to deliver")
    assert validate_plan_body(body, doctor_completable=True, server_bound_media=True) == [], withheld
    if withheld != "plan_metadata.diagnosis_short":
        assert _get(body, "plan_metadata.diagnosis_short") == PLAN["plan_metadata"]["diagnosis_short"]
