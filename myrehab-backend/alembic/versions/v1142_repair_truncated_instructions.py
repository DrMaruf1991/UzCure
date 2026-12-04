"""Complete the abridged translations of the original source-backed instructions.

The original registry's Russian and Uzbek instructions were written as
abridgements of the English: 250+ exercises dropped whole sentences (a starting
position, a slow return, a hold time, the clinical reason), the wall slide's
Russian stopped mid-sentence, and Uzbek counted seconds as "son" ("number").
v1139-v1141 copied them faithfully and only checked that each locale was
present. The repair file holds the complete translations.

KNEE_TKA_STAIR_TRAIN_001 also corrects its English: it told a knee-replacement
patient to lead up the stairs with the operated leg, the reverse of every other
stair-mobility instruction in the catalogue (up with the stronger leg, down
with the weaker).

Only a locale that still holds the exact v1141 text is replaced; a clinician
edit made since v1141 wins and is left untouched. Downgrade is symmetric.
"""
import hashlib
import json
from pathlib import Path

from alembic import op
import sqlalchemy as sa

revision = "v1142_repair_truncated_instructions"
down_revision = "v1141_complete_instruction_locales"
branch_labels = None
depends_on = None

REPAIRS_SHA256 = "a03ba7541fd6c735c6c8fa7442aa2dec4d1e244c2607f1be0cd5a54907680e1d"


def _catalogues():
    directory = Path(__file__).parent.parent / "data"
    raw = (directory / "registry_instruction_repairs_v1142.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != REPAIRS_SHA256:
        raise ValueError("Instruction repair catalogue hash mismatch")
    repairs = json.loads(raw)
    shipped = json.loads((directory / "registry_instructions_v1141.json").read_text(encoding="utf-8"))
    previous = {eid: {locale: shipped[eid][locale] for locale in locales} for eid, locales in repairs.items()}
    return previous, repairs


def _table():
    return sa.table("exercise_library", sa.column("exercise_id", sa.String()), sa.column("instructions", sa.JSON()))


def _replace(source, target):
    table = _table()
    connection = op.get_bind()
    rows = connection.execute(
        sa.select(table.c.exercise_id, table.c.instructions)
        .where(table.c.exercise_id.in_(target))
        .with_for_update()
    ).all()
    for eid, saved in rows:
        if not isinstance(saved, dict):
            continue
        merged = dict(saved)
        for locale, text in target[eid].items():
            if merged.get(locale) == source[eid][locale]:
                merged[locale] = text
        if merged != saved:
            connection.execute(table.update().where(table.c.exercise_id == eid).values(instructions=merged))


def upgrade():
    previous, repairs = _catalogues()
    _replace(previous, repairs)


def downgrade():
    previous, repairs = _catalogues()
    _replace(repairs, previous)
