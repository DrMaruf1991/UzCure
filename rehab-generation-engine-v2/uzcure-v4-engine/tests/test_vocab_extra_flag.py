"""condition_vocab_extra.json applies only when UZCURE_VOCAB_EXTRA=1 (AI adjudication, 2026-12-03)."""
import os
from unittest.mock import patch

from uzcure_v4 import registry as R
from test_v1260_audit_fixes import _sample_row


def rows():
    return [_sample_row(exercise_id="T1", applicable_conditions=["post_stroke_hemiparesis", "ischemic_stroke"]),
            _sample_row(exercise_id="T2", applicable_conditions=["tetraplegia_c5_c7"]),
            _sample_row(exercise_id="T3", applicable_conditions=["hemiplegic_shoulder_subluxation"])]


def test_off_by_default_keeps_owner_rule():
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("UZCURE_VOCAB_EXTRA", None)
        rs = rows()
        vocab, _ = R.load_structure(rs)
        assert "tetraplegia" not in vocab
        assert all(r["_codes"] == [] for r in rs)


def test_on_maps_reviewed_labels_and_adds_codes():
    with patch.dict(os.environ, {"UZCURE_VOCAB_EXTRA": "1"}):
        rs = rows()
        vocab, _ = R.load_structure(rs)
        assert {"tetraplegia", "spasticity", "freezing_of_gait"} <= set(vocab)
        assert rs[0]["_codes"] == ["stroke"]
        assert rs[1]["_codes"] == ["tetraplegia"]
        assert rs[2]["_codes"] == ["stroke"]          # never shoulder_instability (sport instability work)


def test_childrens_labels_never_map_to_a_general_code():
    import json, re
    from pathlib import Path
    d = json.loads((Path(__file__).resolve().parents[1] / "uzcure_v4" / "data" / "condition_vocab_extra.json").read_text())
    ped = re.compile(r"pediat|paediat|child|infant|neonat|juvenile|adolesc|_jia|kids?_", re.I)
    developmental = {"gross_motor_delay", "developmental_delay"}
    bad = [k for k, v in d["map"].items()
           if ped.search(k) and not ped.search(v["code"]) and v["code"] not in developmental
           and k != "infant_carrying_deconditioning"]
    assert bad == []
