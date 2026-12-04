"""Persist complete four-locale instructions for the canonical catalogue."""
import hashlib
import json
from pathlib import Path

from alembic import op
import sqlalchemy as sa

revision = "v1141_complete_instruction_locales"
down_revision = "v1140_instruction_locales"
branch_labels = None
depends_on = None

CATALOGUE_SHA256 = "1a93a6b9ddc0d7a57ae4aa75a13f7f8c6684a06698424d6777adfceb91476c80"


def _catalogues():
    directory = Path(__file__).parent.parent / "data"
    path = directory / "registry_instructions_v1141.json"
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != CATALOGUE_SHA256:
        raise ValueError("Complete instruction catalogue hash mismatch")
    previous = json.loads((directory / "registry_instructions_v1140.json").read_text(encoding="utf-8"))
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
    rows = dict(
        connection.execute(
            sa.select(table.c.exercise_id, table.c.instructions)
            .where(table.c.exercise_id.in_(current))
            .with_for_update()
        ).all()
    )
    if set(rows) != set(current):
        raise ValueError("Missing canonical exercises; catalogue update aborted")

    # Preflight every row before the first write. Existing clinician edits win.
    for eid, expected in current.items():
        saved = rows[eid] or {}
        if not isinstance(saved, dict):
            raise ValueError(f"Instruction edit conflict: {eid}")
        old = previous.get(eid, {})
        for locale in expected:
            value = saved.get(locale)
            if value is not None and value not in (old.get(locale), expected[locale]):
                raise ValueError(f"Instruction edit conflict: {eid}")

    for eid, expected in current.items():
        merged = dict(rows[eid] or {})
        merged.update(expected)
        connection.execute(table.update().where(table.c.exercise_id == eid).values(instructions=merged))


def downgrade():
    previous, current = _catalogues()
    table = _table()
    connection = op.get_bind()
    rows = connection.execute(
        sa.select(table.c.exercise_id, table.c.instructions)
        .where(table.c.exercise_id.in_(current))
        .with_for_update()
    ).all()
    for eid, saved in rows:
        restored = dict(saved or {})
        for locale, inserted in current[eid].items():
            if restored.get(locale) != inserted:
                continue
            if eid in previous and locale in previous[eid]:
                restored[locale] = previous[eid][locale]
            else:
                restored.pop(locale, None)
        # The 2,051 newly authored rows were NULL before this migration. Restore
        # NULL when no later edit or extra locale remains; keep a mapping when
        # a clinician added anything after deployment.
        value = restored if restored or eid in previous else None
        connection.execute(table.update().where(table.c.exercise_id == eid).values(instructions=value))
