"""The preview fixtures are what the engine and the doctor API produce, and nothing else.

Run: PYTHONPATH=. python -m pytest preview/tests -p no:cacheprovider -n 0
(with V2_LIVE_EXPORT=<live export> the export is re-run twice and compared byte for byte with the
committed fixtures; without it those two tests skip and every shape/sanitisation test still runs).
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PREVIEW = ROOT / "preview"
FIXTURES = PREVIEW / "fixtures"
LANGUAGES = ("en", "ru", "uz", "uz-cyrl")
LOGICAL_STAGES = ("assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact")
LIVE = (os.environ.get("V2_LIVE_EXPORT") or "").strip()

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import tests.conftest  # noqa: E402,F401  hermetic settings, as the export uses


def load(language: str) -> dict:
    return json.loads((FIXTURES / f"{language}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("language", LANGUAGES)
def test_poll_is_exactly_the_job_status_response(language):
    """The fixture's `poll` round-trips through the route's own response model unchanged."""
    from app.features.plan_generation.api.schemas import JobStatusResponse

    poll = load(language)["poll"]
    dumped = JobStatusResponse.model_validate(poll).model_dump(mode="json")
    if "poll_after_ms" not in poll:
        dumped.pop("poll_after_ms", None)  # the route drops it once a job cannot change
    assert dumped == poll


@pytest.mark.parametrize("language", LANGUAGES)
def test_result_is_a_fixed_point_of_the_doctor_projection(language):
    """Projecting the fixture's `result` again with routes._clinical_result_view changes nothing:
    it is the clinician view, with no field the projection would add, remove or rewrite."""
    from app.features.plan_generation.api import routes

    result = load(language)["poll"]["result"]
    assert routes._clinical_result_view(json.loads(json.dumps(result)), {}) == result


@pytest.mark.parametrize("language", LANGUAGES)
def test_no_operator_only_key_reaches_the_fixture_result(language):
    """The signed artifact is operator-only except the review records approval waits on, which the
    route re-attaches as `__meta.artifact` (routes.DOCTOR_REVIEW_RECORDS)."""
    from app.features.plan_generation.api.routes import _OPERATOR_KEYS, DOCTOR_REVIEW_RECORDS

    found: list[str] = []

    def walk(value, path=""):
        if isinstance(value, dict):
            for key, item in value.items():
                here = f"{path}.{key}" if path else key
                if here == "__meta.artifact":
                    assert set(item) <= set(DOCTOR_REVIEW_RECORDS), sorted(set(item) - set(DOCTOR_REVIEW_RECORDS))
                elif key in _OPERATOR_KEYS:
                    found.append(here)
                walk(item, here)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                walk(item, f"{path}.{index}")

    walk(load(language)["poll"]["result"])
    assert not found, found


@pytest.mark.parametrize("language", LANGUAGES)
def test_identity_is_sanitised(language):
    fixture = load(language)
    poll = fixture["poll"]
    assert poll["job_id"] == f"preview-{language}"
    assert poll["patient_id"] is None and poll["worker_id"] is None
    metadata = poll["result"]["plan_metadata"]
    assert metadata["patient_name"] == "" and metadata["patient_id"] is None
    assert fixture["language"] == language == poll["output_language"] == poll["result"]["output_language"]
    # `identifier` facts never reach the plan (product rule; IPS STU2 category codes).
    for fact in poll["result"]["case_facts"]:
        annotations = fact.get("assessment_annotations") or {}
        assert "identifier" not in (fact.get("category"), annotations.get("category"))


@pytest.mark.parametrize("language", LANGUAGES)
def test_progression_is_the_engine_order_on_the_recorded_time_base(language):
    from app.features.plan_generation.domain.progress_steps import PROGRESS_STEPS

    fixture = load(language)
    steps = fixture["engine_steps"]
    indices = [PROGRESS_STEPS.index(step) for step in steps]
    assert indices == sorted(indices) and len(set(indices)) == len(indices), steps
    timeline = fixture["progression"]["timeline"]
    times = [entry["at_ms"] for entry in timeline]
    assert times == sorted(times), "the recorded time base never runs backwards"
    assert [e["step"] for e in timeline if e["kind"] == "step"] == steps
    calls = [e for e in timeline if e["kind"] == "call_start"]
    assert [c["stage"] for c in calls] == list(LOGICAL_STAGES), "exactly the three logical calls, in order"
    for entry in timeline:
        assert entry["timing"].split(":", 1)[0] in {"recorded", "derived", "order-only"}
        if entry["kind"] in {"step", "lifecycle"} and entry["step"] != "running":
            assert entry["step"] in PROGRESS_STEPS
    assert fixture["progression"]["total_ms"] == times[-1]
    assert fixture["accounting"]["totals"]["wall_ms"] == times[-1] <= 180_000


@pytest.mark.parametrize("language", LANGUAGES)
def test_accounting_agrees_with_the_doctor_record(language):
    fixture = load(language)
    usage = fixture["poll"]["stage_usage"]
    for call in fixture["accounting"]["calls"]:
        assert float(usage[call["stage"]]["latency_ms"]) == float(call["latency_ms"])
        assert call["outcome"] == "completed"
    assert fixture["accounting"]["physical_calls"] == fixture["accounting"]["logical_calls"] == 3


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_replayed_plan_is_the_plan_the_live_run_delivered(language):
    fidelity = load(language)["replay_fidelity"]
    assert fidelity["identical"], fidelity["differences"]
    assert fidelity["doctor_view_differences"] == []


@pytest.mark.parametrize("language", LANGUAGES)
def test_patient_preview_and_evidence_pack_come_from_the_plan(language):
    fixture = load(language)
    result = fixture["poll"]["result"]
    first_phase = result["phases"][0]
    names = [e["name"] for e in first_phase["exercises"]]
    assert [e["exercise_name"] for e in fixture["patient_preview"]["exercises"]] == names
    pack = fixture["evidence_pack"]
    assert set(pack["cited_pmids"]) <= {a["pmid"] for a in pack["articles"]}
    assert pack["named_without_record"] == []


@pytest.mark.skipif(not LIVE, reason="V2_LIVE_EXPORT (the protected live export) not supplied")
def test_export_is_deterministic_and_equals_the_committed_fixtures(tmp_path):
    sys.path.insert(0, str(PREVIEW))
    import export_fixtures

    first, second = tmp_path / "a", tmp_path / "b"
    assert export_fixtures.main(["--live", LIVE, "--out", str(first)]) == 0
    assert export_fixtures.main(["--live", LIVE, "--out", str(second)]) == 0
    for language in LANGUAGES:
        a = (first / f"{language}.json").read_bytes()
        assert a == (second / f"{language}.json").read_bytes(), f"{language}: two exports differ"
        assert a == (FIXTURES / f"{language}.json").read_bytes(), f"{language}: committed fixture is stale"


@pytest.mark.skipif(not LIVE, reason="V2_LIVE_EXPORT (the protected live export) not supplied")
def test_no_live_identity_survives_in_any_fixture():
    from tests.replay.staging_corpus import load_corpus

    texts = {language: (FIXTURES / f"{language}.json").read_text(encoding="utf-8") for language in LANGUAGES}
    for job in load_corpus(Path(LIVE)):
        metadata = (job.job.get("result_json") or {}).get("plan_metadata") or {}
        name = str(metadata.get("patient_name") or "").strip()
        record_id = str(metadata.get("patient_id") or "").strip()
        for language, text in texts.items():
            assert job.job_id not in text, language
            if name:
                assert name not in text, language
                for part in name.split():
                    if len(part) >= 4:
                        assert part not in text, language
            if record_id:
                assert f'"patient_id": "{record_id}"' not in text, language
