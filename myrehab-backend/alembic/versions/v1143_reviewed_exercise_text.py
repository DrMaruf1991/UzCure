"""Store the reviewed four-language exercise names and instructions.

v1142 repaired the abridgements the completeness rules could see. A review of
all 2,461 canonical exercises, clause by clause against the English, found the
rest those rules could not: Russian and Uzbek instructions that kept every
sentence and number but dropped the clause that carried the safety or dosing
content ("keeping heel down", "for blood flow", "only after clearance"), names
that added or dropped qualifiers, 561 names and instructions whose Uzbek
Cyrillic said something different from the Uzbek Latin, Uzbek Latin written
with ASCII apostrophes instead of the letters oʻ/gʻ and the tutuq belgisi, and
imperial units left unconverted in one language but not another.

registry_exercise_text_v1143.json is the reviewed text; registry_text_v1142.json
is the text it replaces, as shipped by the registry CSV (names) and v1141+v1142
(instructions). A locale is replaced only while it still holds that exact
shipped text, so an edit made since then is kept. English is unchanged.
Downgrade is symmetric.
"""
import hashlib
import json
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "v1143_reviewed_exercise_text"
down_revision = "v1142_repair_truncated_instructions"
branch_labels = None
depends_on = None

REVIEWED_SHA256 = "408defea78199ac505e6e7aa877cfbc0bf4bc837043fe4eecb91c707fe86951d"
PREVIOUS_SHA256 = "9b7e67842813a769aa7414ac71e2546d61d109c3dcda902a606208d6add330a4"
NAME_KEYS = {"ru": "ru", "uz": "uz-Latn", "uz-Latn": "uz-Latn", "uz-Cyrl": "uz-Cyrl"}
INSTRUCTION_LOCALES = ("ru", "uz-Latn", "uz-Cyrl")


def _load(filename, expected):
    raw = (Path(__file__).parent.parent / "data" / filename).read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError(f"{filename} hash mismatch")
    return json.loads(raw)


def _catalogues():
    return _load("registry_text_v1142.json", PREVIOUS_SHA256), _load("registry_exercise_text_v1143.json", REVIEWED_SHA256)


def _table():
    return sa.table(
        "exercise_library",
        sa.column("exercise_id", sa.String()),
        sa.column("display_name", sa.JSON()),
        sa.column("instructions", sa.JSON()),
    )


def _replace(source, target):
    table = _table()
    connection = op.get_bind()
    rows = connection.execute(
        sa.select(table.c.exercise_id, table.c.display_name, table.c.instructions)
        .where(table.c.exercise_id.in_(list(target)))
        .with_for_update()
    ).all()
    for eid, names, instructions in rows:
        values = {}
        if isinstance(names, dict):
            merged = dict(names)
            for key, locale in NAME_KEYS.items():
                if merged.get(key) == source[eid]["name"][locale]:
                    merged[key] = target[eid]["name"][locale]
            if merged != names:
                values["display_name"] = merged
        if isinstance(instructions, dict):
            merged = dict(instructions)
            for locale in INSTRUCTION_LOCALES:
                if merged.get(locale) == source[eid]["instructions"][locale]:
                    merged[locale] = target[eid]["instructions"][locale]
            if merged != instructions:
                values["instructions"] = merged
        if values:
            connection.execute(table.update().where(table.c.exercise_id == eid).values(**values))


def upgrade():
    previous, reviewed = _catalogues()
    _replace(previous, reviewed)


def downgrade():
    previous, reviewed = _catalogues()
    _replace(reviewed, previous)
