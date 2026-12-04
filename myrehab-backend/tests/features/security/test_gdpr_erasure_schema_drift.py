"""GDPR erasure schema-drift guard — a silently-skipped table cannot recur.

``POST /api/gdpr/delete`` (right-to-erasure) deletes a patient's PHI across ~40
tables via literal ``DELETE FROM <table>`` statements. Each runs inside its own
SAVEPOINT with ``except Exception: logger.warning("Skipping {tbl}")`` so that one
failing statement cannot poison the whole transaction (deliberate resilience).

That resilience has a dangerous failure mode: if a table referenced here is
RENAMED or DROPPED (e.g. a schema cleanup like v1032), its ``DELETE`` now targets
a non-existent table, raises, and is **silently swallowed** — the endpoint still
returns success while the patient's PHI survives under the new/other name. That
is a GDPR compliance breach that no runtime test catches, because the end-to-end
erasure test only asserts the endpoint does not 500.

This static guard closes that gap: it extracts every table identifier referenced
in ``gdpr.py``'s SQL and asserts each is a real table in the live ORM schema
(``Base.metadata``). A dropped/renamed table fails CI here — forcing the erasure
list to be updated — instead of silently leaving PHI un-erased. Pure-Python, runs
in the fast job. It complements ``test_phi_samd_endpoints`` (which proves the
cascade RUNS) by proving the cascade is COMPLETE against the current schema.
"""

from __future__ import annotations

import pathlib
import re

import app.models  # noqa: F401 — registers every model on Base.metadata
from app.db.database import Base

_GDPR_SRC = pathlib.Path(app.models.__file__).resolve().parents[1] / "api" / "endpoints" / "gdpr.py"

# Table identifiers in gdpr.py's SQL that are intentionally NOT ORM tables (e.g. a
# raw-SQL-only bookkeeping table with a real migration but no model). Empty today:
# every referenced table has a model. Add here — with a reason — only for a
# deliberately model-less table, never to paper over a genuine drift.
_KNOWN_NON_MODEL_TABLES: frozenset[str] = frozenset()

# Capture the identifier immediately following a table-position SQL keyword.
# CASE-SENSITIVE on purpose: the SQL keywords in gdpr.py are uppercase, while
# Python ``from ...``/``import ...`` and prose are lowercase — matching only the
# uppercase forms cleanly separates real SQL table refs from imports/comments (an
# IGNORECASE match wrongly captures ``from app``, ``import datetime``, etc).
# Parenthesised subqueries (``FROM (SELECT ...)``) don't match the identifier
# class, so they are safely ignored rather than mis-captured.
_TABLE_REF_RE = re.compile(
    r"(?:DELETE\s+FROM|INSERT\s+INTO|UPDATE|FROM|JOIN)\s+([a-z_][a-z0-9_]*)"
)


def _referenced_tables() -> set[str]:
    src = _GDPR_SRC.read_text(encoding="utf-8")
    return set(_TABLE_REF_RE.findall(src))


def test_gdpr_source_file_exists() -> None:
    assert _GDPR_SRC.exists(), f"Expected GDPR endpoint at {_GDPR_SRC}"


def test_every_erasure_table_exists_in_schema() -> None:
    """Every table gdpr.py erases must be a real table in the current ORM schema.

    If this fails, ``gdpr.py`` references a table that no longer exists in
    ``Base.metadata`` — its ``DELETE`` is now a silent no-op (swallowed by the
    per-statement SAVEPOINT), so that PHI would NOT be erased. Fix ``gdpr.py`` to
    target the renamed/replacement table (or drop the dead reference) so erasure
    stays complete.
    """
    schema_tables = set(Base.metadata.tables.keys())
    referenced = _referenced_tables()
    dangling = sorted(referenced - schema_tables - _KNOWN_NON_MODEL_TABLES)
    assert not dangling, (
        "gdpr.py erasure references tables absent from the ORM schema — their "
        f"DELETE is silently skipped, leaving PHI un-erased: {dangling}. Update "
        "app/api/endpoints/gdpr.py to the current table name(s)."
    )


def test_guard_actually_extracts_the_erasure_tables() -> None:
    """Sanity floor: the extractor must find the real erasure surface.

    Guards against the regex silently matching nothing (which would make the
    drift check vacuously pass). The erasure spans ~40 tables; require a healthy
    floor plus a couple of known-critical PHI tables by name.
    """
    referenced = _referenced_tables()
    assert len(referenced) >= 30, (
        f"Only {len(referenced)} erasure tables extracted from gdpr.py; expected "
        ">=30. The extraction regex or the file may have changed shape."
    )
    for critical in ("patients", "daily_logs", "notifications", "patient_medications"):
        assert critical in referenced, (
            f"Critical PHI table '{critical}' not found in gdpr.py erasure — either "
            "erasure coverage regressed or the guard's extractor is broken."
        )
