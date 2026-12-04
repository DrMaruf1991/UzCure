"""v1212: registry references are database-held; the redundant exercise_id index goes.

R17 -- references to a registry row (exercise_library.exercise_id) had no
foreign key (deployed v1208/v1210, staging read-only 2026-10-09):

* exercise_registry_embedding.exercise_id (2461 rows, 0 orphans)
* exercise_library.next_exercise_id / prerequisite_exercise_id (0 set, 0 orphans)

Lifecycle they encode: a registry row is RETIRED (is_active = false, approval
withdrawn), never deleted while anything refers to it. No application path,
script or migration deletes registry rows (searched 2026-10-09); plans,
media registrations and native media already refer to them by key with NO
ACTION. So every new key refuses the delete instead of propagating it:

* fk_registry_embedding_exercise ... ON DELETE RESTRICT. The embedding is
  derived and would lose no clinical history if cascaded, but cascading would
  make deleting a registry row look supported when it is not; a row that must
  really go is retired first, and its embeddings are removed deliberately.
* fk_registry_next_exercise / fk_registry_prerequisite_exercise ... NO ACTION
  DEFERRABLE INITIALLY DEFERRED: one transaction may load a whole progression
  chain in any order; the reference is checked at commit, and a delete of a
  referenced row is refused at commit.

Each key is added NOT VALID and then VALIDATEd (no long exclusive lock while
existing rows are checked); the upgrade first counts orphans and refuses,
naming them, rather than deleting or nulling anything.

R16 -- ix_exercise_library_exercise_id duplicated the unique constraint's own
index exercise_library_exercise_id_key on the same column. Plans compared on a
staging-data copy before and after (work log claude-integ-r1 r16-explain):
every registry lookup and every referencing-key check uses the unique index
once the duplicate is gone, at equal cost. The unique constraint is kept.

Downgrade drops the three keys and recreates the index.

Revision ID: v1212_registry_reference_integrity
Revises: v1211_identity_and_sweep_indexes
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import inspect, text

revision = "v1212_registry_reference_integrity"
down_revision = "v1211_identity_and_sweep_indexes"
branch_labels = None
depends_on = None

_LIB = "exercise_library"
_EMB = "exercise_registry_embedding"
_REDUNDANT = "ix_exercise_library_exercise_id"
# (name, table, column, clause, orphan probe)
_KEYS = (
    ("fk_registry_embedding_exercise", _EMB, "exercise_id", "ON DELETE RESTRICT",
     f"SELECT count(*) FROM {_EMB} e WHERE NOT EXISTS "
     f"(SELECT 1 FROM {_LIB} l WHERE l.exercise_id = e.exercise_id)"),
    ("fk_registry_next_exercise", _LIB, "next_exercise_id",
     "ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED",
     f"SELECT count(*) FROM {_LIB} r WHERE r.next_exercise_id IS NOT NULL AND NOT EXISTS "
     f"(SELECT 1 FROM {_LIB} l WHERE l.exercise_id = r.next_exercise_id)"),
    ("fk_registry_prerequisite_exercise", _LIB, "prerequisite_exercise_id",
     "ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED",
     f"SELECT count(*) FROM {_LIB} r WHERE r.prerequisite_exercise_id IS NOT NULL AND NOT EXISTS "
     f"(SELECT 1 FROM {_LIB} l WHERE l.exercise_id = r.prerequisite_exercise_id)"),
)


def _fks(bind, table):
    return {fk.get("name") for fk in inspect(bind).get_foreign_keys(table)}


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(inspect(bind).get_table_names())
    if _LIB not in tables or bind.dialect.name != "postgresql":
        return
    bind.execute(text("SET LOCAL lock_timeout = '5s'"))
    for name, table, column, clause, probe in _KEYS:
        if table not in tables or name in _fks(bind, table):
            continue
        orphans = int(bind.execute(text(probe)).scalar() or 0)
        if orphans:
            raise RuntimeError(
                f"v1212: {orphans} {table}.{column} value(s) name no registry row; "
                "they are not deleted or nulled by a migration -- reconcile them, then upgrade"
            )
        bind.execute(text(
            f"ALTER TABLE {table} ADD CONSTRAINT {name} FOREIGN KEY ({column}) "
            f"REFERENCES {_LIB} (exercise_id) {clause} NOT VALID"
        ))
        bind.execute(text(f"ALTER TABLE {table} VALIDATE CONSTRAINT {name}"))
    if _REDUNDANT in {ix.get("name") for ix in inspect(bind).get_indexes(_LIB)}:
        op.drop_index(_REDUNDANT, table_name=_LIB)


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(inspect(bind).get_table_names())
    if _LIB not in tables or bind.dialect.name != "postgresql":
        return
    for name, table, *_ in reversed(_KEYS):
        if table in tables and name in _fks(bind, table):
            op.drop_constraint(name, table, type_="foreignkey")
    if _REDUNDANT not in {ix.get("name") for ix in inspect(bind).get_indexes(_LIB)}:
        op.create_index(_REDUNDANT, _LIB, ["exercise_id"])
