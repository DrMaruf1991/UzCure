"""HX RL 7d61e743: an exact registry-name lookup reads every name the registry owns.

The old engine's exact-name lookup compared the phrase with `canonical_name` only, so a
task named by the row's maintained alias or by its authored ru / uz-Latn / uz-Cyrl label
resolved to nothing (staging; fixed in the old engine by 7d61e743, whose regression test
was not carried into v2). The v2 lookup (exercise_repo.pool_for: by_identity, by_name,
by_label) must keep resolving each owned identity to exactly its row. Runs the real
SqlExerciseRepo; no condition or specialty is named, so only an exact identity is offered.
"""

import asyncio

import pytest

from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo
from tests.unit.test_registry_target_coverage import registry_db, row  # noqa: F401

LABELS = {
    "en": "Qzseated reach practice",
    "ru": "Qzупражнение тянуться сидя",
    "uz-Latn": "Qzoʻtirib choʻzilish",
    "uz-Cyrl": "Qzўтириб чўзилиш",
}
ALIAS = "Qzforward reach drill"


@pytest.mark.parametrize("phrase", [
    "Qzcanonical reach", "QZ_OWNED_001", ALIAS, *LABELS.values(),
])
def test_every_owned_identity_resolves_to_its_row(registry_db, phrase):
    registry_db.add_all([
        row("QZ_OWNED_001", [], name="Qzcanonical reach", aliases=[ALIAS], display_name=LABELS),
        row("QZ_OTHER_001", [], name="Independent movement"),
    ])
    registry_db.commit()
    pool = asyncio.run(SqlExerciseRepo(registry_db).pool_for(
        specialties=[], condition_keywords=[], functional_targets=[phrase], limit=40
    ))
    assert [r.exercise_id for r in pool] == ["QZ_OWNED_001"]
    assert pool.functional_targeting["targets"][0]["status"] == "offered"
