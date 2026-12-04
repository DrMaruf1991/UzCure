import json

from uzcure_v4 import corrections, registry


def _row(text, eid="ex1"):
    return {"exercise_id": eid, "clinical_profile": {"safety": {"vital_sign_monitoring": text}}}


def _settings(path):
    return type("S", (), {"registry_source": "file", "registry_file": str(path)})()


def test_off_by_default_rows_untouched(tmp_path, monkeypatch):
    monkeypatch.delenv("V4_REGISTRY_CORRECTIONS", raising=False)
    f = tmp_path / "r.jsonl"
    f.write_text(json.dumps(_row(corrections.OH_OLD)) + "\n")
    cat = registry.load_catalog(_settings(f))
    assert cat.rows[0]["clinical_profile"]["safety"]["vital_sign_monitoring"] == corrections.OH_OLD
    assert "load_time_corrections" not in cat.info


def test_on_corrects_exact_text_only(tmp_path, monkeypatch):
    monkeypatch.setenv("V4_REGISTRY_CORRECTIONS", "1")
    edited = corrections.OH_OLD + " (owner edit)"
    f = tmp_path / "r.jsonl"
    f.write_text("\n".join(json.dumps(r) for r in [_row(corrections.OH_OLD, "a"), _row(edited, "b"),
                                                     {"exercise_id": "c"}]) + "\n")
    cat = registry.load_catalog(_settings(f))
    got = {r["exercise_id"]: ((r.get("clinical_profile") or {}).get("safety") or {}).get("vital_sign_monitoring")
           for r in cat.rows}
    assert got == {"a": corrections.OH_NEW, "b": edited, "c": None}
    assert cat.info["load_time_corrections"] == {"R1_orthostatic_in_session": 1}


def test_new_text_keeps_start_limits_and_stop_criteria():
    for must in ("> 185", "< 90", ">= 20 mmHg with symptoms", ">= 30 mmHg", "below 90"):
        assert must in corrections.OH_NEW


def test_meta_status_reports_applied_corrections(tmp_path, monkeypatch):
    from pathlib import Path
    monkeypatch.setenv("V4_REGISTRY_CORRECTIONS", "1")
    sample = Path(__file__).resolve().parent / "fixtures" / "registry_sample.jsonl"
    rows = [json.loads(x) for x in sample.read_text(encoding="utf-8").splitlines() if x.strip()]
    rows[0].setdefault("clinical_profile", {}).setdefault("safety", {})["vital_sign_monitoring"] = corrections.OH_OLD
    f = tmp_path / "r.jsonl"
    f.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    cat = registry.load_catalog(_settings(f))
    reg = registry.Registry(cat.rows, str(tmp_path), sync_source="file", catalog=cat.info)
    assert reg.status()["load_time_corrections"] == {"R1_orthostatic_in_session": 1}
