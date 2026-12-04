"""v1156: reviewed Russian and Uzbek Cyrillic registry text without Latin prose (RG-11, OM-66).

Fourteen locale texts in nine exercises kept Latin prose inside Cyrillic text: journal names
(BMJ, NEJM), eponyms (Mirels, Novak, Miller), programme names (Rock Steady Boxing, Parkinson
Wellness Recovery ... Moves) and the abbreviation-shaped word Wmax. Each correction translates or
transliterates only those words, as the Uzbek Cyrillic text already did for Mirels/Novak/Miller;
every other word, number and clinical statement is the shipped v1143 text, unchanged. The ratchet
tests/unit/test_registry_cyrillic_text_keeps_latin_only_as_names_or_codes.py measures the result.

registry_exercise_text_v1156_rg11.json holds, per locale, [shipped text, reviewed text]. A locale
is replaced only while it still holds the shipped text (an edit made since is kept). Idempotent.
Downgrade is symmetric. English and Uzbek Latin are untouched.

Revision ID: v1156_registry_cyrillic_text_without_latin_prose
Revises: v1155_plan_generation_checkpoint_entries
"""

import hashlib
import json
from pathlib import Path

import sqlalchemy as sa

from alembic import op

revision = "v1156_registry_cyrillic_text_without_latin_prose"
down_revision = "v1155_plan_generation_checkpoint_entries"
branch_labels = None
depends_on = None

CORRECTIONS_SHA256 = "b09d930f3d99ab9d6001c77c716779912bfab9461617b3363593c02f24eef097"
COLUMN = {"name": "display_name", "instructions": "instructions"}


def corrections():
    raw = (Path(__file__).parent.parent / "data" / "registry_exercise_text_v1156_rg11.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != CORRECTIONS_SHA256:
        raise ValueError("registry_exercise_text_v1156_rg11.json hash mismatch")
    return json.loads(raw)


def _table():
    return sa.table(
        "exercise_library",
        sa.column("exercise_id", sa.String()),
        sa.column("display_name", sa.JSON()),
        sa.column("instructions", sa.JSON()),
    )


def _apply(direction: int) -> None:
    """direction 1: shipped -> reviewed; 0: reviewed -> shipped."""
    data = corrections()
    table = _table()
    connection = op.get_bind()
    rows = connection.execute(
        sa.select(table.c.exercise_id, table.c.display_name, table.c.instructions).where(
            table.c.exercise_id.in_(list(data))
        )
    ).all()
    for exercise_id, names, instructions in rows:
        current = {"display_name": names, "instructions": instructions}
        values = {}
        for field, locales in data[exercise_id].items():
            column = COLUMN[field]
            stored = current[column]
            if isinstance(stored, str):
                stored = json.loads(stored)
            if not isinstance(stored, dict):
                continue
            merged = dict(stored)
            for locale, pair in locales.items():
                if merged.get(locale) == pair[1 - direction]:
                    merged[locale] = pair[direction]
            if merged != stored:
                values[column] = merged
        if values:
            connection.execute(table.update().where(table.c.exercise_id == exercise_id).values(**values))


def upgrade() -> None:
    _apply(1)


def downgrade() -> None:
    _apply(0)
