"""OB-3, ER-M2, OM-104, OM-105: a registry pool read reports what it took and what it found.

The instruction/video lookup had no timer, and nothing counted how many offered rows carried
a stored instruction per plan language or a reviewed video; run metrics lived only in
purgeable job rows. The pool now attaches `registry_read` (timings and counts, no case text)
to its audit, which reaches the job record, and logs the same as `registry_pool_read`.
Runs the real SqlExerciseRepo over a real (SQLite) table.
"""

import asyncio
import json
import logging

from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo
from tests.unit.test_registry_target_coverage import registry_db, row  # noqa: F401


def test_the_pool_read_reports_timings_and_counts(registry_db, caplog):
    registry_db.add_all([
        row("WITH_TEXT", ["qzcondition"], instructions={"en": "Stand.", "ru": "Встаньте.", "uz-Latn": "Turing.", "uz-Cyrl": "Туринг."}),
        row("EN_ONLY", ["qzcondition"], instructions={"en": "Sit."}),
        row("NO_TEXT", ["qzcondition"]),
    ])
    registry_db.commit()
    with caplog.at_level(logging.INFO):
        pool = asyncio.run(SqlExerciseRepo(registry_db).pool_for(
            specialties=[], condition_keywords=["qzcondition"], limit=40
        ))
    metrics = pool.functional_targeting["registry_read"]
    assert metrics["offered"] == 3 and metrics["index_rows"] == 3
    assert metrics["offered_with_stored_instruction"] == {"en": 2, "ru": 1, "uz": 1, "uz-cyrl": 1}
    assert metrics["offered_with_reviewed_video"] == 0
    assert metrics["offered_with_candidate_video"] == 0
    assert metrics["index_read_ms"] >= 0 and metrics["rows_read_ms"] >= 0
    assert metrics["index_snapshot_reused"] is False
    logged = [r.getMessage() for r in caplog.records if r.getMessage().startswith("registry_pool_read ")]
    assert len(logged) == 1
    assert json.loads(logged[0].split(" ", 1)[1]) == metrics
    assert "qzcondition" not in logged[0] and "WITH_TEXT" not in logged[0]
