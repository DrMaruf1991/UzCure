"""Model-registry completeness guard — closes the model-import drift root.

Background (the recurrence this prevents):
``alembic/env.py`` and ``app/scripts/create_missing_tables`` and the schema-drift
gate all need EVERY ORM model registered on ``Base.metadata``. Registration happens
as an import side effect, so the metadata is only complete if every model module is
actually imported. Historically that was ensured by TWO hand-maintained lists — one
in ``app/models/__init__.py`` and a duplicate ~113-line block in ``alembic/env.py``.
A duplicated list drifts: the v1032 cleanup deleted three model files but left their
imports dangling in ``env.py``, breaking ``alembic`` at import time and turning the
schema-drift gate red.

The fix made ``app.models`` the single source of truth (``env.py`` now just does
``import app.models``). This test guards the ONE remaining drift vector: a new model
file added under ``app/models/`` but never wired into ``app/models/__init__.py``.
Such a model would be silently absent from ``Base.metadata`` — its table would look
"migration-only" (or, with no migration, vanish from the schema entirely). This runs
in the fast (SQLite) test job with no Postgres needed, so the guard fires on every
CI run, not only when the Postgres gate is reachable.
"""

from __future__ import annotations

import importlib
import pkgutil
import sys

import app.models
from app.db.database import Base

# Modules under app/models/ that are intentionally NOT ORM model modules (helpers,
# base classes, enums with no table). Empty today — every file defines at least one
# mapped table. If a genuine non-model helper is ever added here, list it with a
# one-line reason so the omission stays a reviewed decision, not silent drift.
_KNOWN_NON_MODEL_MODULES: frozenset[str] = frozenset()


def _model_module_names() -> set[str]:
    """Every ``app/models/*.py`` module name (excluding the package ``__init__``)."""
    return {
        name
        for _finder, name, ispkg in pkgutil.iter_modules(app.models.__path__)
        if not ispkg
    }


def test_every_model_file_is_imported_by_app_models() -> None:
    """``import app.models`` must import every model module — no silent omissions.

    If this fails, a file was added under ``app/models/`` but not imported by
    ``app/models/__init__.py``. Its model(s) are absent from ``Base.metadata``, so
    alembic autogenerate, ``create_missing_tables`` and the schema-drift gate would
    all miss it. Fix: add ``from app.models.<name> import <Model>`` to
    ``app/models/__init__.py`` (or, for a genuine non-model helper, add it to
    ``_KNOWN_NON_MODEL_MODULES`` with a reason).
    """
    expected = _model_module_names() - _KNOWN_NON_MODEL_MODULES
    imported = {
        name.rsplit(".", 1)[-1]
        for name in sys.modules
        if name.startswith("app.models.") and name.count(".") == 2
    }
    missing = sorted(expected - imported)
    assert not missing, (
        "Model files present under app/models/ but NOT imported by "
        f"app/models/__init__.py: {missing}. Each is absent from Base.metadata. "
        "Add its import to app/models/__init__.py so the single registry stays "
        "complete (this is the drift the v1032 regression came from)."
    )


def test_app_models_registers_a_nonempty_table_set() -> None:
    """Sanity floor: the canonical registry must actually register tables.

    Guards against a refactor that accidentally empties ``__init__.py`` (which would
    make ``env.py``'s ``target_metadata`` empty and let autogenerate propose dropping
    the whole schema). The count is a floor, not an exact pin, so adding models does
    not require touching this test.
    """
    assert len(Base.metadata.tables) >= 150, (
        f"app.models registered only {len(Base.metadata.tables)} tables; expected "
        ">=150. app/models/__init__.py may have lost imports — env.py's alembic "
        "target_metadata derives from this."
    )


def test_no_model_module_import_is_lossy() -> None:
    """Importing each model module directly must not add tables beyond app.models.

    This asserts ``app.models`` is a true SUPERSET of importing any single model
    module — i.e. the registry is not missing a module that some other code path
    imports. If importing a module surfaces a NEW table, that module (or one it pulls
    in transitively) is not reachable from ``app/models/__init__.py``.
    """
    baseline = set(Base.metadata.tables)
    for name in sorted(_model_module_names() - _KNOWN_NON_MODEL_MODULES):
        importlib.import_module(f"app.models.{name}")
    after = set(Base.metadata.tables)
    newly = sorted(after - baseline)
    assert not newly, (
        "Importing model modules directly surfaced tables absent from app.models: "
        f"{newly}. app/models/__init__.py does not reach every model module."
    )
