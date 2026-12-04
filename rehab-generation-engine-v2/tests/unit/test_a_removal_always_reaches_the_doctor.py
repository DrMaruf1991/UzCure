"""The decision that removed an item always reaches the doctor (root FIT-4).

`candidate_runner.c4_findings` keys every finding by the item it is about and
folds later checks of the same item into the first one (candidate_runner.py
:284-290; allow-list of unfolded codes :155-170). On staging stroke job
bdd24020 the pipeline raised, in this order, `registry_asset_review_required`
(candidate_pipeline.py:2490) and `registry_exercise_need_unbound_withheld`
(:2601) about phases.1.exercises.0 "Practicing Transfers". The withhold was
folded under the asset finding: the doctor read "instructions or demonstration
missing" about an exercise the engine had REMOVED, and the removal itself was
never delivered (result.__meta.safety.finding_kinds counts it; result.findings
has no row). The same fold dropped `unverifiable_facts_withheld` on hip
092c21f0 and stroke, and `registry_exercise_need_mismatch_withheld` on stroke.
Live probe: scratchpad/staging-probes/FIT-4/probe.js (before.txt).
"""

from __future__ import annotations

from app.features.plan_generation.application.candidate_runner import c4_findings

PATH = "phases.1.exercises.0"
SUBJECTS = {PATH: {"text": "Practicing Transfers When One Side Is Weak (Hemiparesis)", "source": "plan"}}


def _stroke_pair() -> list[dict]:
    """The two findings exactly as candidate_pipeline raises them, in its order."""
    return [
        {"kind": "registry_asset_review_required", "outcome": "DOCTOR_ATTENTION",
         "detail": "Missing exercise instructions or demonstration assets require source and rights review; "
                   "discovered assets are not approved content.", "paths": [PATH], "subjects": SUBJECTS},
        {"kind": "registry_exercise_need_unbound_withheld", "outcome": "DOCTOR_ATTENTION",
         "detail": "1 library exercise(s) did not name a need they were offered for and were withheld from the plan",
         "paths": [PATH], "subjects": SUBJECTS},
    ]


def test_a_withheld_exercise_is_reported_as_withheld():
    codes = [row.code for row in c4_findings(_stroke_pair(), "en")]
    assert "REGISTRY_EXERCISE_NEED_UNBOUND_WITHHELD" in codes, codes
    assert "REGISTRY_ASSET_REVIEW_REQUIRED" in codes, codes


def test_a_withheld_fact_is_reported_beside_its_quotation_check():
    rows = c4_findings([
        {"kind": "fact_source_quote_invalid", "outcome": "", "detail": "quote", "paths": ["facts[30].source_quote"]},
        {"kind": "unverifiable_facts_withheld", "outcome": "PROCEED", "detail": "withheld", "paths": ["facts[30]"]},
    ], "en")
    assert [row.code for row in rows] == ["FACT_SOURCE_QUOTE_INVALID", "UNVERIFIABLE_FACTS_WITHHELD"]


def test_every_withhold_kind_the_pipeline_raises_is_never_folded():
    """Invariant guard: a removal kind added to the pipeline later is covered by the
    same rule (its `_withheld` name), never silently folded."""
    import inspect
    import re

    from app.features.plan_generation.application import candidate_pipeline
    from app.features.plan_generation.application.candidate_runner import removes_content

    source = inspect.getsource(candidate_pipeline)
    kinds = set(re.findall(r'"([a-z_]+_withheld)"', source)) | {
        k.lower() for k in re.findall(r"\b([A-Z_]+_WITHHELD)\b", source)}
    assert kinds, "the scan lost the pipeline's withhold kinds"
    for kind in sorted(kinds):
        assert removes_content(kind.upper()), kind
        rows = c4_findings([{"kind": "progression_criteria_unsourced", "outcome": "PROCEED", "paths": ["phases.0.goal"]},
                            {"kind": kind, "outcome": "PROCEED", "paths": ["phases.0.goal"]}], "en")
        assert kind.upper() in [row.code for row in rows], kind
