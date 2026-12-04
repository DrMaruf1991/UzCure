"""Regression & contract tests for v1259 automated DB->engine sync, integrity gate, and clinical retrieval."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from uzcure_v4 import core, engine
from uzcure_v4.api import App
from uzcure_v4.config import Settings
from uzcure_v4.registry import (
    EXPORT_SQL,
    Registry,
    verify_registry_integrity,
    write_atomic_snapshot,
)
from uzcure_v4.service import BadRequest, Service
from uzcure_v4.store import MemoryStore


def _make_row(
    eid: str,
    name: str = "Sit-to-Stand Transfer",
    specialty: str = "neuro",
    *,
    phases=None,
    conds=None,
    contra=None,
    prec=None,
    icf=None,
    pmids=None,
    ev_level: str = "A",
    verified_sources=None,
    video_status: str = "verified",
) -> dict:
    return {
        "exercise_id": eid,
        "canonical_name": name,
        "display_name": {
            "en": name,
            "ru": f"Упражнение: {name}",
            "uz": f"Mashq: {name}",
            "uz-Latn": f"Mashq: {name}",
            "uz-Cyrl": f"Машқ: {name}",
        },
        "aliases": ["chair rise", "STS"],
        "specialty": specialty,
        "body_region": "lower_extremity",
        "category": "functional",
        "subcategory": "transfer",
        "allowed_phases": phases if phases is not None else ["subacute", "chronic"],
        "applicable_conditions": conds if conds is not None else ["stroke"],
        "contraindications": contra if contra is not None else ["unstable_fracture"],
        "precautions": prec if prec is not None else ["monitor_orthostatic_bp"],
        "safety_level": "low",
        "default_sets": "2-3",
        "default_reps": "8-12",
        "default_hold": None,
        "default_frequency": "3-5x/week",
        "dosage_ranges": {"sets_min": 2, "sets_max": 3, "reps_min": 8, "reps_max": 12, "rpe_max": 13},
        "equipment_needed": ["sturdy_chair"],
        "supervision_level": "minimal_supervision",
        "instructions": {
            "en": "Sit at the front edge of a sturdy chair with feet flat hip-width apart. Lean trunk forward nose over toes and stand up smoothly without momentum. Control descent back to sitting.",
            "ru": "Сядьте на край устойчивого стула, стопы на ширине бедер. Наклоните корпус вперед и плавно встаньте без рывка. Медленно сядьте обратно.",
            "uz-Latn": "Mustahkam stul chetiga oʻtiring, oyoqlar yelka kengligida. Gavdani oldinga egib, silliq turing va nazorat bilan qayta oʻtiring.",
            "uz-Cyrl": "Мустаҳкам стул четига ўтиринг, оёқлар елка кенглигида. Гавдани олдинга эгиб, силлиқ туринг ва назорат билан қайта ўтиринг.",
        },
        "video_url": "https://uzcure.com/media/exercise-videos/test.mp4" if video_status == "verified" else None,
        "video_status": video_status,
        "evidence_level": ev_level,
        "evidence_pmids": pmids if pmids is not None else ["27145936"],
        "icf_codes": icf if icf is not None else ["d4104", "b730"],
        "progression_criteria": "Complete 3x12 controlled reps without upper-limb push-off for 2 consecutive sessions.",
        "difficulty_rank": 3,
        "next_exercise_id": None,
        "prerequisite_exercise_id": None,
        "clinical_profile": {
            "identification": {"target_muscles": ["quadriceps", "gluteus maximus"], "functional_purpose": {"en": "Restore independent chair transfers"}},
            "safety": {"stop_criteria": ["Systolic BP > 200 mmHg or drop > 20 mmHg", "Dizziness or chest pain"]},
        },
        "evidence_provenance": {
            "verified_sources": verified_sources
            if verified_sources is not None
            else [
                {
                    "pmid": "27145936",
                    "doi": "10.1161/STR.0000000000000098",
                    "title": "Guidelines for Adult Stroke Rehabilitation and Recovery",
                    "journal": "Stroke",
                    "year": 2016,
                    "society": "AHA/ASA",
                    "url": "https://pubmed.ncbi.nlm.nih.gov/27145936/",
                    "evidence_quality": "High",
                    "recommendation_strength": "Class I, Level A",
                    "population_studied": "Adults post-stroke",
                    "section_or_recommendation": "Task-specific sit-to-stand and lower-extremity strengthening are recommended for stroke mobility recovery.",
                    "evidence_type": "direct_exercise_guideline",
                }
            ]
        },
    }


def test_export_sql_enforces_offerable_approved_predicate():
    sql = EXPORT_SQL.lower()
    assert "is_active is true" in sql
    assert "approval_status" in sql
    assert "'approved'" in sql
    assert "clinical_profile" in sql
    assert "evidence_provenance" in sql
    assert "icf_codes" in sql
    assert "evidence_pmids" in sql


def test_verify_registry_integrity_counts_and_rejects_bad_catalogs():
    assert verify_registry_integrity([])["ok"] is False
    r1 = _make_row("EX_A_001")
    r2 = _make_row("EX_A_001")
    dup_res = verify_registry_integrity([r1, r2])
    assert dup_res["ok"] is False
    assert any("duplicate" in e for e in dup_res["errors"])

    good = verify_registry_integrity([_make_row("EX_A_001"), _make_row("EX_B_001", video_status="placeholder")])
    assert good["ok"] is True
    assert good["rows"] == 2
    assert good["missing_4lang_name"] == 0
    assert good["missing_4lang_instr"] == 0
    assert good["with_pmids"] == 2
    assert good["with_icf"] == 2
    assert good["with_contraindications"] == 2
    assert good["with_phases"] == 2
    assert good["with_verified_video"] == 1


def test_atomic_snapshot_write_and_read(tmp_path: Path):
    snap = tmp_path / "registry-snapshot.jsonl"
    rows = [_make_row("Z_001"), _make_row("A_001")]
    write_atomic_snapshot(snap, rows)
    lines = [json.loads(ln) for ln in snap.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert [r["exercise_id"] for r in lines] == ["A_001", "Z_001"]


def test_atomic_reload_swaps_and_rolls_back_on_integrity_failure(tmp_path: Path, monkeypatch):
    good_file = tmp_path / "good.jsonl"
    write_atomic_snapshot(good_file, [_make_row("EX_1")])
    s = Settings(registry_source="file", registry_file=str(good_file), openai_api_key="", data_dir=str(tmp_path))
    reg0 = Registry([_make_row("EX_1")], tmp_path, sync_source="file")
    reg0.vecs = [[1.0, 0.0]]
    app = App(s, service=Service(s, reg0, MemoryStore()))
    assert app.meta()["registry"]["rows"] == 1

    # Valid update -> atomic swap succeeds
    write_atomic_snapshot(good_file, [_make_row("EX_1"), _make_row("EX_2")])
    res = app.reload_registry(force=True)
    assert res["reloaded"] is True
    assert res["rows"] == 2
    assert len(app.svc.reg.rows) == 2

    # Broken update (empty catalog) -> integrity fails, previous 2-row catalog preserved (rollback)
    good_file.write_text("", encoding="utf-8")
    with pytest.raises(BadRequest, match="registry_integrity_failed"):
        app.reload_registry(force=True)
    assert len(app.svc.reg.rows) == 2
    assert "registry_integrity_failed" in app.meta()["registry"]["last_sync_error"]


def test_slot_search_uses_activity_condition_groups_and_explicit_icf():
    r_weak = _make_row(
        "EX_WEAK",
        "Sit-to-Stand Transfer",
        phases=["maintenance"],
        contra=[],
        prec=[],
        icf=[],
        pmids=[],
        ev_level="C",
        verified_sources=[],
    )
    r_strong = _make_row(
        "EX_STRONG",
        "Sit-to-Stand Transfer",
        phases=["subacute", "chronic"],
        contra=["unstable_fracture"],
        prec=["monitor_orthostatic_bp"],
        icf=["d4104", "b730"],
        pmids=["27145936"],
        ev_level="A",
    )
    reg = Registry([r_weak, r_strong])
    # Equal activity embeddings: explicit ICF matches are a retrieval signal,
    # not evidence of clinical approval or authority of a recorded dose.
    reg.vecs = [[1.0, 0.0], [1.0, 0.0]]
    ranked, groups = engine.slot_search(reg, "sit to stand transfer d4104", [1.0, 0.0], frozenset({"stroke"}), k=2)
    assert ranked[0]["exercise_id"] == "EX_STRONG"
    assert set(groups["activity"]) == {"EX_STRONG", "EX_WEAK"}
    assert set(groups["index_condition"]) == {"EX_STRONG", "EX_WEAK"}
    assert core.card(reg.by_id["EX_STRONG"])["allowed_phases"] == ["subacute", "chronic"]

    # Changing unreviewed evidence labels/safety-field presence cannot replace
    # relevance with a claim of authority. No explicit ICF in this query.
    baseline = engine.slot_search(reg, "sit to stand transfer", [1.0, 0.0], frozenset(), k=2)
    for row in reg.rows:
        row["evidence_level"] = "C" if row["exercise_id"] == "EX_STRONG" else "A"
        row["evidence_pmids"] = [] if row["exercise_id"] == "EX_STRONG" else ["27145936"]
        row["allowed_phases"] = ["acute"]
    assert engine.slot_search(reg, "sit to stand transfer", [1.0, 0.0], frozenset(), k=2)[1] == baseline[1]


def test_internal_evidence_proposes_pmid_without_fabricating_external_verification():
    r = _make_row("EX_STROKE_STS")
    reg = Registry([r])
    hits = reg.internal_evidence_for_domain(
        "mobility_exercise",
        "task-specific sit-to-stand stroke rehabilitation mobility",
        frozenset({"stroke"}),
        [r],
        k=2,
    )
    assert len(hits) == 1
    assert hits[0]["pmid"] == "27145936"
    assert hits[0]["retraction_status"] == "registry_metadata_unverified_pubmed"
    assert hits[0]["source_channel"] == "internal_registry"


def test_card_exposes_compact_internal_clinical_metadata():
    r = _make_row("EX_CARD_001")
    c = core.card(r)
    assert c["allowed_phases"] == ["subacute", "chronic"]
    assert c["icf_codes"] == ["d4104", "b730"]
    assert c["evidence_pmids"] == ["27145936"]
    assert c["evidence_level"] == "A"
    assert c["stop_criteria"]
    assert c["difficulty_rank"] == 3
