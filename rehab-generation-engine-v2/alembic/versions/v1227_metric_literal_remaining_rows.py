"""The two remaining English reviewed texts whose locales carry a metric literal (Fable, FABLE-C34-PRE-AUDIT F3).

A scan of every v1143 entry with the engine's own literal rule (numeric_equivalence.same_literal_numbers)
finds four rows whose Russian and Uzbek texts state a converted unit the English does not: v1226 closed
ACL_STEP_UP_001 and HIP_OA_BRIDGE_MARCH_001; this revision closes HIP_AQUATIC_001 ("85°F" -> "29 °C")
and SPT_THROW_INTERVAL_001 ("45ft", "60, 90, 120ft", "150-180ft" -> "14 m", "18, 27, 37 m", "46-55 m"),
the literal sets the reviewed translations already state. Any plan binding either row closed every
non-English presentation (candidate fa7c04b0 host gate: bench four-language corpus, ru view UNVERIFIED).
Only a row that still holds the exact v1143 English is changed; the locales are untouched; downgrade is
symmetric. tests/unit/test_candidate_31_roots.py H asserts no v1143 row drifts once v1226 and v1227 apply.
"""
import hashlib
import json
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "v1227_metric_literal_remaining_rows"
down_revision = "v1226_metric_literal_in_english_text"
branch_labels = None
depends_on = None
DATA_SHA256 = "3d6be904dd2a20efbbcb457a749ba039aa0f7f12fec4aaf569e277aab4d9446e"


def _rows():
    raw = (Path(__file__).parent.parent / "data" / "registry_exercise_text_v1227_metric.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != DATA_SHA256:
        raise ValueError("registry_exercise_text_v1227_metric.json hash mismatch")
    return json.loads(raw)


def corrections():
    """The rows this revision corrects, keyed by exercise id (the host chain test reads it)."""
    return _rows()


def _table():
    return sa.table(
        "exercise_library",
        sa.column("exercise_id", sa.String()),
        sa.column("instructions", sa.JSON()),
    )


def _apply(direction: int) -> None:
    """direction 1: shipped -> metric English ("before" -> "after"); 0: back. Only a row whose English
    is exactly the source text changes; the locales are untouched. Written with SQLAlchemy Core like
    v1156/v1185 so the reviewed-text chain runs on the test database as well as on PostgreSQL
    (the first form used jsonb_set, which the host chain test's SQLite cannot run; candidate 46)."""
    source, target = ("before", "after") if direction else ("after", "before")
    data = corrections()
    table = _table()
    connection = op.get_bind()
    rows = connection.execute(
        sa.select(table.c.exercise_id, table.c.instructions).where(table.c.exercise_id.in_(list(data)))
    ).all()
    for exercise_id, instructions in rows:
        stored = instructions
        if isinstance(stored, str):
            stored = json.loads(stored)
        if not isinstance(stored, dict) or stored.get("en") != data[exercise_id][source]:
            continue
        connection.execute(
            table.update()
            .where(table.c.exercise_id == exercise_id)
            .values(instructions={**stored, "en": data[exercise_id][target]})
        )


def upgrade() -> None:
    _apply(1)


def downgrade() -> None:
    _apply(0)
