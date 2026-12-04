"""Persist four instruction locales for the 410 exercises with source text.

This is a translation release, not clinical approval of the source procedures.
The other 2,051 catalogue entries have no source instructions in this release.
"""
import hashlib
import json
from pathlib import Path

from alembic import op
import sqlalchemy as sa

revision = "v1140_instruction_locales"
down_revision = "v1139_registry_instructions"
branch_labels = None
depends_on = None


def _catalogues():
    directory = Path(__file__).parent.parent / "data"
    raw = (directory / "registry_instructions_v1140.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != "0b4574a295db6bdf1178c70df08a81ca5583713901f698d7538f220b7a472aad":
        raise ValueError("Instruction translation catalogue hash mismatch")
    previous = json.loads((directory / "registry_instructions_v1139.json").read_text(encoding="utf-8"))
    return previous, json.loads(raw)


def _table():
    return sa.table("exercise_library", sa.column("exercise_id", sa.String()), sa.column("instructions", sa.JSON()))


def upgrade():
    previous, current = _catalogues()
    table = _table()
    connection = op.get_bind()
    # A fresh schema has no registry to translate. Provision the pinned
    # catalogue separately after schema upgrade; readiness must attest it.
    # A populated but incomplete catalogue still takes the strict failure path.
    if connection.execute(sa.select(sa.func.count()).select_from(table)).scalar_one() == 0:
        return
    rows = dict(connection.execute(sa.select(table.c.exercise_id, table.c.instructions).where(table.c.exercise_id.in_(current)).with_for_update()).all())
    if set(rows) != set(current):
        raise ValueError("Missing canonical exercises; import the catalogue before translating instructions")
    # Preflight all rows before writing. Never overwrite a clinician's edits.
    for eid, expected in current.items():
        saved = rows[eid] or {}
        if not isinstance(saved, dict) or any(
            value is not None and value not in (previous[eid].get(locale), expected.get(locale))
            for locale, value in saved.items() if locale in expected
        ):
            raise ValueError(f"Instruction edit conflict: {eid}")
    for eid, expected in current.items():
        saved = dict(rows[eid] or {})
        saved.update(expected)
        connection.execute(table.update().where(table.c.exercise_id == eid).values(instructions=saved))


def downgrade():
    previous, current = _catalogues()
    table = _table()
    connection = op.get_bind()
    for eid, saved in connection.execute(sa.select(table.c.exercise_id, table.c.instructions).where(table.c.exercise_id.in_(current)).with_for_update()).all():
        restored = dict(saved or {})
        for locale, value in current[eid].items():
            if restored.get(locale) == value:
                if locale in previous[eid]:
                    restored[locale] = previous[eid][locale]
                else:
                    restored.pop(locale, None)
        connection.execute(table.update().where(table.c.exercise_id == eid).values(instructions=restored))
