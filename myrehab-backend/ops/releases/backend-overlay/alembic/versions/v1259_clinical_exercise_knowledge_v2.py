"""Adopt live production revision v1259_clinical_exercise_knowledge_v2 into the Alembic chain.

Production moved from `v1258_job_write_journal` to `v1259_clinical_exercise_knowledge_v2` via
captured SQL (`concurrent-release-capture/v1259_clinical_exercise_knowledge_v2.sql`, SHA-256
`b392cad7d23211344314e6b15ff7b1c19253f0153127c4c5818f776178f4e7fd`). Because this revision ID
is byte-equal to live `alembic_version`, Alembic recognizes production cleanly and executes
nothing on already-upgraded databases.

On fresh databases and v1258 clones, this migration executes the hash-pinned frozen SQL
(`alembic/frozen/v1259_clinical_exercise_knowledge_v2_20261129.sql`, sections 1–6 only):
  * No `BEGIN;` / `COMMIT;` (Alembic owns the transaction).
  * No section 7 `UPDATE alembic_version` (Alembic owns the version stamp).
  * No registry row INSERT/UPDATE/DELETE (data belongs to the release process, not schema DDL).
  * The pgvector HNSW index (`ix_exercise_registry_embedding_hnsw_1024`) is created only when
    the PostgreSQL `vector` type is installed (matching v611/v1011 precedent).

Downgrade refuses: the added columns and tables carry the concurrent release's clinical data.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from alembic import op

revision = "v1259_clinical_exercise_knowledge_v2"
down_revision = "v1258_job_write_journal"
branch_labels = None
depends_on = None

FROZEN_SQL_NAME = "v1259_clinical_exercise_knowledge_v2_20261129.sql"
FROZEN_SQL_SHA256 = "d711eaf66f63e6e00e6746662b1ba7dfd6dd3a80a564258f3e557ca658fb5897"
HNSW_MARK = "-- pgvector HNSW cosine index"


def load_frozen_ddl_parts() -> tuple[str, str]:
    """Load and hash-verify the frozen v1259 DDL, returning (core_ddl, hnsw_ddl)."""
    path = Path(__file__).resolve().parents[1] / "frozen" / FROZEN_SQL_NAME
    raw = path.read_bytes()
    actual_sha = hashlib.sha256(raw).hexdigest()
    if actual_sha != FROZEN_SQL_SHA256:
        raise RuntimeError(
            f"Frozen {FROZEN_SQL_NAME} SHA-256 mismatch: expected {FROZEN_SQL_SHA256}, got {actual_sha}"
        )
    text = raw.decode("utf-8")
    if "alembic_version" in text or "BEGIN;" in text or "COMMIT;" in text:
        raise RuntimeError(f"Frozen {FROZEN_SQL_NAME} must not contain transaction wrappers or alembic_version writes")
    if HNSW_MARK not in text:
        raise RuntimeError(f"Frozen {FROZEN_SQL_NAME} is missing expected HNSW marker")
    idx = text.index(HNSW_MARK)
    return text[:idx], text[idx:]


def upgrade() -> None:
    bind = op.get_bind()
    core_ddl, hnsw_ddl = load_frozen_ddl_parts()
    bind.exec_driver_sql(core_ddl)
    has_vector = bind.exec_driver_sql(
        "SELECT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'vector')"
    ).scalar()
    if has_vector:
        bind.exec_driver_sql(hnsw_ddl)


def downgrade() -> None:
    raise RuntimeError(
        "v1259_clinical_exercise_knowledge_v2 is not reversible here: its columns and tables carry "
        "the concurrent release's clinical data. Use that release's own rollback with its owner."
    )
