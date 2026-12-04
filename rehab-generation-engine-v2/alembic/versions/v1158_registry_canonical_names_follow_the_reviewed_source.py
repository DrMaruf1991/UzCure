"""v1158: 21 registry canonical names follow the reviewed registry source (RG-8, OM-64).

The registry rows were seeded from app/services/registries/*.py, whose canonical names for 21 exercises
differ from the reviewed source data/registry-import/exercise_registry_v5_2461.csv (hash-pinned by v1139):
14 carry "→" arrows standing for a qualifier ("Wall Sit (PFPS → Pain-Free Range)"), 7 are the earlier
lower-case forms ("Pivot transfer SCI"). The host seeder only inserts, so the stored names never healed.

registry_canonical_names_v1158_rg8.json holds, per exercise_id, [seeded name, reviewed CSV name]; every
pair was derived from the two sources by tests/unit/test_registry_names_follow_the_reviewed_source.py.
A name is replaced only while it still holds the seeded value (an edit made since is kept). Idempotent.
Downgrade is symmetric. Display names (four languages) are untouched: they already carry the reviewed text.

Revision ID: v1158_registry_canonical_names_follow_the_reviewed_source
Revises: v1157_registry_rows_unapproved_by_default
"""

import hashlib
import json
from pathlib import Path

import sqlalchemy as sa

from alembic import op

revision = "v1158_registry_canonical_names_follow_the_reviewed_source"
down_revision = "v1157_registry_rows_unapproved_by_default"
branch_labels = None
depends_on = None

NAMES_SHA256 = "6c5f78efcedd8940866d35679a98061e0e81dd4fdc1a9e03a29937291074354e"


def names():
    raw = (Path(__file__).parent.parent / "data" / "registry_canonical_names_v1158_rg8.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != NAMES_SHA256:
        raise ValueError("registry_canonical_names_v1158_rg8.json hash mismatch")
    return json.loads(raw)


def _apply(direction: int) -> None:
    """direction 1: seeded -> reviewed; 0: reviewed -> seeded."""
    table = sa.table("exercise_library", sa.column("exercise_id", sa.String()), sa.column("canonical_name", sa.String()))
    connection = op.get_bind()
    for exercise_id, pair in names().items():
        connection.execute(
            table.update()
            .where(table.c.exercise_id == exercise_id, table.c.canonical_name == pair[1 - direction])
            .values(canonical_name=pair[direction])
        )


def upgrade() -> None:
    _apply(1)


def downgrade() -> None:
    _apply(0)
