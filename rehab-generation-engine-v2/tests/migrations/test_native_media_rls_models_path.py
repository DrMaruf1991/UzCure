"""The models-path RLS installer protects managed native objects like the migration does.

RC-028 trace: app.db.native_media_rls (the live counterpart of the frozen v1204
policies, as app.db.source_permission_rls is of v1197-v1200) had no caller.
app.db.rls.apply_rls_policies -- the installer for every schema built from the
models (create_all + policies: the PostgreSQL models-path test schema and the
missing-table repair path) -- applied the source-permission policies but never
the native-object ones, so managed_media_objects was left without RLS on that
path while the migrated path forces default-deny RLS with exact read/insert
policies. Runs on a throwaway PostgreSQL database (pg_scratch_database).
"""

from sqlalchemy import create_engine, text

from tests.fixture_schema import create_tables


def _policies(engine):
    with engine.connect() as connection:
        rls = connection.execute(text(
            "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname='managed_media_objects'"
        )).one()
        names = {row[0] for row in connection.execute(text(
            "SELECT policyname FROM pg_policies WHERE tablename='managed_media_objects'"
        ))}
    return tuple(rls), names


def test_models_path_installs_native_object_rls(pg_scratch_database):
    import app.models  # noqa: F401 -- the whole model graph, as the models path builds it
    from app.db.database import Base
    from app.db.rls import apply_rls_policies, drop_all_rls_policies

    engine = create_engine(pg_scratch_database)
    try:
        with engine.begin() as connection:
            connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        # The source-permission policies the installer also applies reference
        # clinical tables (plan_exercises, caregiver_links, ...): build the
        # full models-path schema, exactly what conftest._pg_build_schema does.
        create_tables(engine, *Base.metadata.sorted_tables)
        apply_rls_policies(engine)
        rls, names = _policies(engine)
        assert rls == (True, True)
        assert names == {"native_identity_read", "native_identity_insert", "native_identity_catalogue_insert"}
        # The symmetric teardown removes them too (no dangling policy dependency).
        drop_all_rls_policies(engine)
        assert _policies(engine)[1] == set()
    finally:
        engine.dispose()
