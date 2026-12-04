"""Actual doctor API roundtrip preserves registry-bound master authority."""
from copy import deepcopy
from types import SimpleNamespace

from app.features.plan_generation.application.plan_presentations import make_master, empty_presentations


def test_read_projection_roundtrip_does_not_change_master_or_registry_binding(monkeypatch):
    from tests.features.plan_generation.api import review_route_harness as harness
    client, factory = harness.build(monkeypatch)
    result = harness.plan()
    exercise = result["phases"][0]["exercises"][0]
    exercise.update(exercise_id="EX-1", instructions="Extend the knee while seated.")
    body = {k: deepcopy(v) for k, v in result.items() if k != "__meta"}
    body["output_language"] = "en"
    row = SimpleNamespace(exercise_id="EX-1", registry_content_sha256="a"*64,
        canonical_name=exercise["name"], display_name_en=exercise["name"],
        display_name_ru="Stored Russian title", display_name_uz_latn="Stored Uzbek title",
        display_name_uz_cyrl="Stored Cyrillic title",
        instructions={"en":exercise["instructions"],"ru":"Stored ru","uz-Latn":"Stored uz","uz-Cyrl":"Stored cyrl"})
    master = make_master(body, [row])
    assert master["registry_text_bindings"]
    result["__meta"]["artifact"] = {"clinical_master":master, "plan_presentations":empty_presentations(master,"en")}
    harness.add_job(factory, job_id="presentation-roundtrip", result=result)
    first = client.get("/api/plans/jobs/presentation-roundtrip?presentation_language=en")
    assert first.status_code == 200, first.text
    result_view = first.json()["result"]
    assert result_view["phases"][0]["exercises"][0]["exercise_id"] == "EX-1"
    assert "dose_applicability" in result_view["phases"][0]["exercises"][0]
    accepted = client.post("/api/plans/jobs/presentation-roundtrip/edit", json={
        "edited_result":result_view, "expected_edit_count":0, "edited_language":"en",
        "expected_master_revision":master["revision"]})
    assert accepted.status_code == 200, accepted.text
    current = client.get("/api/plans/jobs/presentation-roundtrip?presentation_language=en").json()
    from app.models.plan_generation_job import PlanGenerationJob
    with factory() as db:
        stored = db.query(PlanGenerationJob).filter_by(id="presentation-roundtrip").one().result_json
    actual = stored["__meta"].get("clinical_master", master)
    assert actual["plan"] == master["plan"]
    assert actual["registry_text_bindings"] == master["registry_text_bindings"]
    assert current["result"]["__meta"]["presentation"]["master_revision"] == master["revision"]
