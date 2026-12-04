"""Defensive table backstop + RLS application (run after ``alembic upgrade heads``).

As of migration ``v1015_create_model_only_tables`` every ORM table -- including the
ones historically created only here via ``create_all`` (country_formulary,
who_essential_medicines, pilot_studies, ...) -- has a real Alembic migration. So in
the normal boot flow this script's ``create_all(checkfirst=True)`` creates NOTHING:
the migrations already created every table.

It is kept for two reasons: (1) a defensive backstop -- it would still create a table
if a future ORM model shipped without a migration (the schema drift gate fails CI in
that case first), and (2) to apply RLS policies, which are not part of SQLAlchemy
metadata and so are never produced by ``create_all``. ``checkfirst=True`` leaves all
migration-managed tables untouched.
"""

from __future__ import annotations

import logging

import app.models  # noqa: F401 — registers every ORM model on Base.metadata
from app.db.database import Base, engine

logger = logging.getLogger(__name__)


def main() -> None:
    before = set(_table_names())
    Base.metadata.create_all(bind=engine, checkfirst=True)
    after = set(_table_names())
    created = sorted(after - before)
    if created:
        logger.info(
            "[create_missing_tables] created %d table(s): %s", len(created), ", ".join(created)
        )
    else:
        logger.info("[create_missing_tables] nothing missing — all model tables present")

    # RLS policies are not part of SQLAlchemy metadata, so create_all does not
    # create them. Apply them here too (idempotent, Postgres-only) so a
    # create_all-built schema matches what the migration produces.
    from app.db.rls import (
        apply_patient_scoped_rls_policies,
        apply_recipient_scoped_rls_policies,
        apply_rls_policies,
    )

    apply_rls_policies(engine)
    apply_patient_scoped_rls_policies(engine)
    apply_recipient_scoped_rls_policies(engine)

    # New tenant tables must acquire the same API guard as migrated tables.
    # The API switch must not enable global strict policies for mobile's role.
    from app.db.rls_context_guard import api_context_guard_enabled, apply_api_context_guards

    if api_context_guard_enabled():
        with engine.begin() as connection:
            apply_api_context_guards(connection)


def _table_names() -> list[str]:
    from sqlalchemy import inspect

    return inspect(engine).get_table_names()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    main()
