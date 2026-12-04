"""The English reviewed text carries the metric literal its Russian and Uzbek texts carry.

v1143 converted imperial units in the Russian and Uzbek instructions ("4 inches" ->
"10 см", "2 inches" -> "5 см") and left the English unchanged. The four-language
fidelity check (numeric_equivalence.can_resolve_words) requires every literal of a
presented text to be a literal of its English, so these two approved texts read as
numeric drift and closed every non-English presentation of any plan that bound them
(staging 2026-10-17 15:11, job 1a956aa8: a verified five-exercise plan served in no
language; Fable, FABLE-C28-AUDIT item 4). The English now states the metric value its
reviewed translations state: "10 cm", "5 cm" - the same literal set, so no alignment
evidence is needed (an English carrying both literals was tried on candidate 32 and
left the dropped "4" unprovable: bench ru view UNVERIFIED). Only a row that still holds
the exact v1143 English is changed; the locales are untouched. Downgrade is symmetric.
"""
import hashlib
import json
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "v1226_metric_literal_in_english_text"
down_revision = "v1225_generation_strategy_identity"
branch_labels = None
depends_on = None
DATA_SHA256 = "b97707ceaecd226d8a2ec7a47f40a4d3f0752e5157276afe1a43d2636013f640"


def _rows():
    raw = (Path(__file__).parent.parent / "data" / "registry_exercise_text_v1226_metric.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != DATA_SHA256:
        raise ValueError("registry_exercise_text_v1226_metric.json hash mismatch")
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
