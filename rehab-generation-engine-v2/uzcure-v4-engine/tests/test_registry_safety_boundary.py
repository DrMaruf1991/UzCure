"""Regression for production card omissions, NULL collapse and list truncation."""
from uzcure_v4 import core, engine
from uzcure_v4.registry import Registry, PKG_DATA
import json


def row(contraindications):
    return {"exercise_id": "SAFETY_BOUNDARY", "canonical_name": "Boundary fixture", "specialty": "msk",
            "contraindications": contraindications, "precautions": ["Recorded precaution"],
            "allowed_phases": ["recorded_phase"], "instructions": {"en": "Recorded instruction."}}


def verify_registry(source):
    registry = Registry([source])
    plan = {"phases": [{"goal": "Recorded goal", "exercises": [
        {"exercise_id": source["exercise_id"], "need_id": "N1", "note": ""}]}], "statements": []}
    return engine.items_for_verify(plan, {}, registry, {"ex0_0"})[0]["registry"]


def test_unknown_and_explicit_empty_remain_distinct_at_both_model_boundaries():
    for build in (core.card, verify_registry):
        assert build(row(None))["contraindications"] is None
        assert build(row([]))["contraindications"] == []


def test_every_recorded_safety_entry_and_phase_reaches_both_boundaries():
    source = row([f"Recorded restriction {i}" for i in range(8)])
    for build in (core.card, verify_registry):
        offered = build(source)
        for field in ("contraindications", "precautions", "allowed_phases"):
            assert offered[field] == source[field]


def test_recording_status_does_not_certify_placeholder_as_safe():
    for build in (core.card, verify_registry):
        offered = build(row([None, "", "None (adapt to ability)"]))
        assert offered["safety_metadata_recording"]["contraindications"] == "not_recorded"
        assert offered["safety_metadata_recording"]["precautions"] == "recorded"


def test_all_condition_codes_reach_both_model_boundaries():
    source = row([])
    vocab = json.loads((PKG_DATA / 'condition_vocab.json').read_text(encoding='utf-8'))['map']
    distinct = {}
    for raw, value in vocab.items():
        if value['group'] != 'non_diagnostic':
            distinct.setdefault(value['code'], raw)
    source['applicable_conditions'] = list(distinct.values())[:12]
    registry = Registry([source])
    normalized = registry.by_id[source['exercise_id']]
    assert len(normalized['_codes']) == 12
    assert core.card(normalized)['conditions'] == normalized['_codes']
    assert verify_registry(source)['conditions'] == normalized['_codes']
