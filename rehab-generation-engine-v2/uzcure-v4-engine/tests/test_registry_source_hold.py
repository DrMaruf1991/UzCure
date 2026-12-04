"""A stored source hold cannot be cleared by the model or a dose-only receipt."""
import copy
from types import SimpleNamespace

import pytest
from uzcure_v4 import engine
from uzcure_v4.prescription_authority import prescription_hold


def row(markers):
    return {"exercise_id": "held", "canonical_name": "Recorded activity", "version": 2,
            "instructions": {"en": "Disputed executable instruction"},
            "clinical_profile": {"withheld_numeric_authority": markers},
            "_codes": ["test"], "dose_v1": {}}


def draft():
    exercise = dict(exercise_id="held", need_id="N1", note="", side="not_applicable",
                    sets=1, reps=1, hold_seconds=None, duration_minutes=None,
                    sessions_per_day=1, days_per_week=1, intensity=None)
    return dict(phases=[dict(name="case", goal="test", progression=dict(
        text="", source_ids=[], unsourced=True), exercises=[exercise])], statements=[],
        doctor_questions=[], needs_disposition=[], uncovered_needs=[])


@pytest.mark.parametrize("markers", [
    {"hold": {"status": "withheld_narrative_default_hold_conflict"}},
    {"rpe": {"status": "withheld_narrative_borg_cap_conflict"}},
    {"neck_float_device_safety": {"status": "withheld_device_age_clinical_review_required"}},
    {"unknown": {"status": "withheld_new_scope"}}, {"hold": None}, None, [],
])
def test_source_hold_survives_explicit_offer_and_current_numeric_receipt(markers):
    r = row(markers)
    r["dose_review"] = dict(contract=engine.DOSE_REVIEW_EXPORT_CONTRACT,
        source_contract=engine.DOSE_REVIEW_SOURCE_CONTRACT, row_id=1, audit_id=1,
        registry_version=2, review_id="numeric-only", dose_sha256=engine._exported_dose_digest(r))
    assert engine.has_current_dose_review(r)
    reg = SimpleNamespace(by_id={"held": r})
    plan = draft()
    ctx = dict(by_need={"N1": ["held"]}, duration=None, evidence_ids=[],
               assess=dict(facts=[], restrictions=[], medications=[], care_needs=[],
                           retrieval_needs=[dict(id="N1")]))
    issues, _ = engine.check(plan, ctx, reg)
    assert any(x.get("code") == "REGISTRY_SOURCE_HOLD" for x in issues)
    for view in engine.render(plan, reg, "en").values():
        assert view["phases"][0]["exercises"] == []


def test_retrieval_filters_before_budget_and_keeps_registry_history():
    bad = row({"hold": {"status": "withheld_narrative_default_hold_conflict"}})
    good = copy.deepcopy(bad)
    good.update(exercise_id="good", clinical_profile={})
    reg = SimpleNamespace(rows=[bad, good], dense=lambda _: [(1, 0), (.5, 1)],
                          bm25=lambda _: [(1, 0), (.5, 1)])
    selected, groups = engine.slot_search(reg, "activity", [1.0], frozenset({"test"}), 1)
    assert [x["exercise_id"] for x in selected] == ["good"]
    assert groups == {"activity": ["good"], "index_condition": ["good"]}
    assert reg.rows[0]["instructions"]["en"] == "Disputed executable instruction"


def test_dimension_only_and_mixed_scope():
    r = row({"infant_rpe": {"status": "withheld_inapplicable_infant_self_rating"}})
    assert prescription_hold(r) is None
    r["clinical_profile"]["withheld_numeric_authority"]["hold"] = {
        "status": "withheld_narrative_default_hold_conflict"}
    assert prescription_hold(r)
