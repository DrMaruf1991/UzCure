"""Regression tests for v1260 ASTRA x FABLE root-cause engine fixes."""
from __future__ import annotations

import copy
import math
import pytest
import concurrent_harness as H

from uzcure_v4 import registry as R, core, platform


def _sample_row(**overrides):
    base = {
        "exercise_id": "TEST_EX_001",
        "canonical_name": "Chair Sit to Stand",
        "display_name": {
            "en": "Chair Sit to Stand",
            "ru": "Вставание со стула",
            "uz": "Stuldan turish",
            "uz-Latn": "Stuldan turish",
            "uz-Cyrl": "Стулдан туриш",
        },
        "instructions": {
            "en": "Stand smoothly from a sturdy chair.",
            "ru": "Плавно встаньте со стула.",
            "uz-Latn": "Mustahkam stuldan sekin turing.",
            "uz-Cyrl": "Мустаҳкам стулдан секин туринг.",
        },
        "specialty": "neuro",
        "body_region": "LL",
        "category": "functional",
        "subcategory": "transfer",
        "allowed_phases": ["subacute", "chronic"],
        "applicable_conditions": ["post_stroke_hemiparesis", "ischemic_stroke"],
        "contraindications": ["unstable_fracture"],
        "precautions": ["monitor_balance"],
        "safety_level": "low",
        "default_sets": "2-3",
        "default_reps": "8-12",
        "default_hold": None,
        "default_frequency": "3-5x/week",
        "dosage_ranges": {"sets_min": 2, "sets_max": 3, "reps_min": 8, "reps_max": 12, "frequency": "3-5x/week"},
        "equipment_needed": ["chair"],
        "supervision_level": "minimal_supervision",
        "evidence_pmids": ["27145936"],
        "icf_codes": ["d410", "d450"],
        "video_status": "placeholder",
    }
    base.update(overrides)
    return base


@pytest.mark.skipif(not H.PG_URL, reason="V4_TEST_PG_URL isolated PostgreSQL required")
@pytest.mark.parametrize("legacy", [False, True])
def test_real_postgres_export_rejects_null_pending_and_inactive(legacy):
    db = H.Database(receipts=not legacy)
    try:
        for eid, active, approval in [("A", True, "approved"), ("B", True, None),
                                      ("C", True, "pending_review"), ("D", False, "approved")]:
            db.insert(_sample_row(exercise_id=eid), is_active=active, approval_status=approval)
        mode = R.LEGACY_VERIFIED_ABSENT if legacy else "required"
        rows = R.rows_from_postgres(db.url, receipt_projection=mode)
        assert [row["exercise_id"] for row in rows] == ["A"]
    finally:
        db.close()


def test_missing_locale_is_reported_and_consumer_refuses_unproved_target():
    good = _sample_row()
    res_ok = R.verify_registry_integrity([good])
    assert res_ok["ok"] is True
    assert res_ok["missing_4lang_name"] == 0
    assert res_ok["missing_4lang_instr"] == 0

    bad_name = copy.deepcopy(good)
    bad_name["display_name"]["ru"] = ""
    res_bad_n = R.verify_registry_integrity([bad_name])
    assert res_bad_n["ok"] is True
    assert res_bad_n["missing_4lang_name"] == 1

    bad_instr = copy.deepcopy(good)
    bad_instr["instructions"]["uz-Cyrl"] = ""
    res_bad_i = R.verify_registry_integrity([bad_instr])
    assert res_bad_i["ok"] is True
    assert res_bad_i["missing_4lang_instr"] == 1
    # A missing translation does not invalidate unrelated rows. It also cannot
    # borrow a positive proof for the absent target or silently pass as English.
    from test_registry_localization_boundary import _minimal_job
    en = good["instructions"]["en"]
    key = "reg:TEST_EX_001:v1:instructions"
    proof = {"key": key, "exercise_id": "TEST_EX_001", "version": 1, "field": "instructions",
             "en": en, "targets": {"ru": good["instructions"]["ru"], "uz": good["instructions"]["uz-Latn"],
                                      "uz_cyrl": None}, "ru": True, "uz": True, "uz_cyrl": True}
    job = _minimal_job(["TEST_EX_001"], reg_fid={key: proof})
    request = {"claims": [], "shared_context": {"questions": [], "presentation_texts": [
        {"id": key, "en": en, "ru": good["instructions"]["ru"],
         "uz": good["instructions"]["uz-Latn"], "uz_cyrl": None}]}}
    answer, _ = platform.verify_answer(job, request, refs={}, source_id="case", policy_version="test")
    fidelity = answer["presentation_fidelity"][0]
    assert fidelity["ru"] is True
    assert fidelity["uz"] is True
    assert fidelity["uz_cyrl"] is False


def test_unadjudicated_synonyms_stay_raw_without_invented_diagnoses():
    rows = [
        _sample_row(exercise_id="T1", applicable_conditions=["post_stroke_hemiparesis", "ischemic_stroke"], specialty="neuro"),
        _sample_row(exercise_id="T2", applicable_conditions=["oropharyngeal_dysphagia"], specialty="dysphagia"),
        _sample_row(exercise_id="T3", applicable_conditions=["type_2_diabetes", "metabolic_syndrome"], specialty="metabolic"),
        _sample_row(exercise_id="T4", applicable_conditions=["transtibial_amputation"], specialty="amputee_prosthetic"),
        _sample_row(exercise_id="T5", applicable_conditions=["post_covid_19_condition"], specialty="long_covid"),
    ]
    original = [copy.deepcopy(row["applicable_conditions"]) for row in rows]
    R.load_structure(rows)
    for row, conditions in zip(rows, original):
        assert row["_codes"] == []
        assert row["applicable_conditions"] == conditions
        assert core.card(row)["conditions"] == conditions
    exact = [_sample_row(exercise_id="EXACT", applicable_conditions=["stroke"]),
             _sample_row(exercise_id="FALSE_STEM", applicable_conditions=["hip_disarticulation"], specialty="icu")]
    R.load_structure(exact)
    assert exact[0]["_codes"] == ["stroke"]
    assert "icu_acquired_weakness" not in exact[1]["_codes"]


def test_dense_cosine_preserves_order_independent_of_vector_magnitude():
    reg = R.Registry([_sample_row(exercise_id="E1"), _sample_row(exercise_id="E2")], sync_source="test")
    reg.vecs = [[1.0, 0.0, 0.0], [0.0, 2.0, 0.0]]
    ranked = reg.dense([0.5, 1.0, 0.0])
    assert ranked[0][1] == 1 and math.isclose(ranked[0][0], 1 / math.sqrt(1.25))
    assert ranked[1][1] == 0 and math.isclose(ranked[1][0], 0.5 / math.sqrt(1.25))
    assert reg.dense([5.0, 10.0, 0.0]) == ranked
    with pytest.raises(core.ProviderError):
        reg.dense([float("nan"), 1.0, 0.0])
