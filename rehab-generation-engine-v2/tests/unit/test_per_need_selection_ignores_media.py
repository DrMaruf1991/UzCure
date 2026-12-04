from dataclasses import replace
import pytest
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from tests.bench.fixtures import bench_pool

@pytest.mark.parametrize("size", [1, 3, 8])
def test_per_need_clinical_payload_is_independent_of_video_availability(size):
    pool = bench_pool(size)
    payloads = []
    for available in (False, True):
        rows = [replace(row, has_verified_video=available, video_url="https://media.example/clip" if available else None) for row in pool]
        needs = [{"need_id": f"need-{i}", "query": "documented movement", "origin_ids": ["case_history"], "restrictions": ["source-bound restriction"], "candidates": [{"exercise_id": row.exercise_id, "rank": i + 1, "has_video": available}]} for i, row in enumerate(rows)]
        payloads.append(CandidatePipeline._candidates_by_need_rows(needs, rows, "en"))
    assert payloads[0] == payloads[1]
    for index, need in enumerate(payloads[0]):
        candidate = need["candidates"][0]
        assert "has_video" not in candidate
        assert "video_url" not in candidate
        assert candidate["registry_id"] == pool[index].exercise_id
        assert candidate["rank"] == index + 1
        assert need["restrictions"] == ["source-bound restriction"]
        assert need["origin_ids"] == ["case_history"]
        assert {k:v for k,v in candidate.items() if k != "rank"} == CandidatePipeline._candidate_row(pool[index], "en")
