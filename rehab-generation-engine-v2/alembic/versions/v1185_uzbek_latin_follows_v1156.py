"""v1185: the Uzbek Latin twins of v1156's Uzbek Cyrillic corrections.

v1156 translated or transliterated Latin prose inside six Uzbek Cyrillic texts (the journal names
BMJ and NEJM, the programme names Rock Steady Boxing and Parkinson Wellness Recovery ... Moves, the
word Wmax) and left their Uzbek Latin texts as shipped. The two scripts of one language then said
different words, which the registry integrity gate refuses (`uzbek_scripts_diverge`; found by the
2026-10-06 staging deploy of v2 81a54e6). Each correction here makes the Uzbek Latin text carry the
same words as its v1156 Cyrillic text and changes nothing else; for names the stored `uz` key
mirrors `uz-Latn` and follows it. tests/unit/test_every_shipped_registry_text_passes_the_deploy_gate.py
runs the gate's checks over every text the migrations write.

registry_exercise_text_v1185_uz_latn.json holds, per locale, [shipped text, reviewed text]. A locale
is replaced only while it still holds the shipped text (an edit made since is kept). Idempotent.
Downgrade is symmetric.

Revision ID: v1185_uzbek_latin_follows_v1156
Revises: v1184_notices_without_patient_name
"""

import hashlib
import json
from pathlib import Path

import sqlalchemy as sa

from alembic import op

revision = "v1185_uzbek_latin_follows_v1156"
down_revision = "v1184_notices_without_patient_name"
branch_labels = None
depends_on = None

CORRECTIONS_SHA256 = "cbf098f6b0caed56f7db8b12b7402bf267f2415193f5114b49e858449a3cfa16"
COLUMN = {"name": "display_name", "instructions": "instructions"}


def corrections():
    raw = (Path(__file__).parent.parent / "data" / "registry_exercise_text_v1185_uz_latn.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != CORRECTIONS_SHA256:
        raise ValueError("registry_exercise_text_v1185_uz_latn.json hash mismatch")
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
