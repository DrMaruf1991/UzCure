"""Coordinate all mutable website startup stages under the migration lock.

Stages run in this process: no orphan child can continue mutating after this
coordinator exits. No environment flag can assert that a lock is already held.
"""
import logging
import os
import runpy
import sys
from alembic import command
from alembic.config import Config
from app.db.bootstrap_lock import bootstrap_lock

logger = logging.getLogger(__name__)
REQUIRED_STEPS = (
    ("app.scripts.create_missing_tables", ()),
    ("app.scripts.provision_canonical_registry", ("--bootstrap-empty",)),
    ("app.services.registry_clinical_metadata", ("--apply",)),
    ("app.services.registry_dose_receipt_projection", ("--reconcile", "--apply")),
    ("app.scripts.resign_plan_artifacts", ("--apply",)),
    ("app.seeds.run_all", ()),
    ("app.seeds.seed_eb_content", ()),
)

def run_module(module, args):
    before = sys.argv
    try:
        sys.argv = [module, *args]
        try:
            runpy.run_module(module, run_name="__main__", alter_sys=True)
        except SystemExit as exc:
            if exc.code not in (None, 0):
                raise RuntimeError(f"Bootstrap stage {module} failed with exit {exc.code}") from exc
    finally:
        sys.argv = before

def migrate(connection):
    cfg = Config("alembic.ini")
    cfg.attributes["connection"] = connection
    # The single head, never "heads": "heads" applied parallel branches silently,
    # in an order alembic chose (three branches off v1204 on 2026-10-08), while
    # `alembic upgrade head` in gates and deploys refused the same tree. A forked
    # chain now stops the boot. The engine keeps one head (alembic/HEAD,
    # tests/migrations/test_the_chain_is_linear.py), so this never refuses a
    # correct tree.
    command.upgrade(cfg, "head")

def bootstrap(connection, *, runner=run_module, migrator=migrate):
    with bootstrap_lock(connection):
        runner("app.scripts.cleanup_duplicate_current_plans", ("--apply",))
        migrator(connection)
        for module, args in REQUIRED_STEPS:
            runner(module, args)
        for variable, module, option in (
            ("REGISTRY_IMPORT_CSV", "app.scripts.import_exercise_registry_csv", "--csv"),
            ("VIDEO_MANIFEST_CSV", "app.scripts.link_exercise_videos", "--manifest"),
        ):
            path = os.getenv(variable)
            if path:
                try:
                    runner(module, (option, path, "--apply"))
                except Exception as exc:
                    # Preserve the optional import contract and record failure;
                    # the same coordinator still covers any partial mutation.
                    logger.warning("Optional bootstrap stage %s failed (%s)", module, type(exc).__name__)
        # Engine ROOT V1 / V1-BOOT (app/scripts/library_media.py). The boot does only the
        # fast, idempotent database work: with LIBRARY_MEDIA_ACTOR set (the staging deploy),
        # the owner's staging-only video rights (production grants nothing), then the
        # read-only invariant reviewed offerable library videos == resolvable managed
        # objects. Video FILE registration never runs in the boot: copying 959 files held
        # it ~2.2 h and the API never became healthy (staging a9d9869, 2026-10-11). It is
        # the separate, resumable `python -m app.scripts.library_media --register` command,
        # run after the API is healthy, holding no bootstrap lock. Optional media never
        # stops the boot (owner media rule 2); the readiness payload reports it.
        actor = os.getenv("LIBRARY_MEDIA_ACTOR", "").strip()
        try:
            runner("app.scripts.library_media", ("--rights", "--apply") if actor else ("--check",))
        except Exception as exc:
            logger.warning("Library media stage failed (%s)", type(exc).__name__)

def main(*, runner=run_module, migrator=migrate):
    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool

    from app.core.config import settings
    from app.db.database import build_connect_args, engine

    # The coordinator holds the lock for the whole bootstrap on a connection of
    # its own. Every stage opens connections from `engine`, whose pool is sized
    # for serving processes (one connection, no overflow, when the runtime role
    # is separate); taking the lock connection from that pool left none for the
    # stages, and each boot died at "QueuePool limit of size 1 overflow 0".
    url = engine.url.render_as_string(hide_password=False)
    coordinator = create_engine(url, poolclass=NullPool,
                                connect_args=build_connect_args(url, settings.DB_SSLMODE))
    try:
        with coordinator.connect() as connection:
            bootstrap(connection, runner=runner, migrator=migrator)
    finally:
        coordinator.dispose()

if __name__ == "__main__":
    main()
