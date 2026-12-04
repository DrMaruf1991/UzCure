"""Executable coordinated startup: each stage runs under the actual lock seam."""
from contextlib import contextmanager
from pathlib import Path
import pytest
from app.scripts import bootstrap as module


def test_all_mutable_stages_share_one_coordinator_and_the_actual_migration_connection(monkeypatch):
    connection=object();active=[];calls=[]
    @contextmanager
    def lock(actual):
        assert actual is connection
        active.append(True)
        try:yield
        finally:active.pop()
    def run(name,args):
        assert active
        calls.append((name,args))
    def migrate(actual):
        assert active and actual is connection
        calls.append(('alembic',('heads',)))
    monkeypatch.setattr(module,'bootstrap_lock',lock)
    monkeypatch.setenv('REGISTRY_IMPORT_CSV','fixture.csv')
    monkeypatch.setenv('VIDEO_MANIFEST_CSV','fixture-video.csv')
    monkeypatch.setenv('BOOTSTRAP_LOCK_HELD','1')  # Not an accepted lock bypass.
    module.bootstrap(connection,runner=run,migrator=migrate)
    names=[name for name,args in calls]
    assert names==['app.scripts.cleanup_duplicate_current_plans','alembic',
        'app.scripts.create_missing_tables','app.scripts.provision_canonical_registry',
        'app.services.registry_clinical_metadata','app.scripts.resign_plan_artifacts',
        'app.seeds.run_all','app.seeds.seed_eb_content',
        'app.scripts.import_exercise_registry_csv','app.scripts.link_exercise_videos']
    assert not active


def test_failed_required_step_does_not_continue_to_later_mutation(monkeypatch):
    entered=[]
    @contextmanager
    def lock(connection):yield
    def run(name,args):
        entered.append(name)
        if name=='app.scripts.create_missing_tables':raise ValueError('synthetic stage failure')
    monkeypatch.setattr(module,'bootstrap_lock',lock)
    with pytest.raises(ValueError,match='synthetic'):
        module.bootstrap(object(),runner=run,migrator=lambda c:None)
    assert entered==['app.scripts.cleanup_duplicate_current_plans','app.scripts.create_missing_tables']


def test_module_failure_propagates_and_restores_argv(monkeypatch):
    import sys
    before=sys.argv
    def failure(*args,**kwargs):raise SystemExit(2)
    monkeypatch.setattr(module.runpy,'run_module',failure)
    with pytest.raises(RuntimeError,match='exit 2'):module.run_module('synthetic.module',('--apply',))
    assert sys.argv is before


def test_legacy_advice_retirement_is_not_repeated_after_workers_start():
    source=(Path(__file__).parents[2]/'app/main.py').read_text(encoding='utf-8')
    assert 'seed_eb_content(_eb_db)' not in source
    assert ('app.seeds.seed_eb_content',()) in module.REQUIRED_STEPS


def _two_head_chain(tmp_path):
    """A disposable alembic chain with two heads off one base (the 2026-10-08 shape)."""
    versions = tmp_path / "versions"
    versions.mkdir()
    (tmp_path / "env.py").write_text(
        "from alembic import context\n"
        "connection = context.config.attributes['connection']\n"
        "context.configure(connection=connection, target_metadata=None)\n"
        "with context.begin_transaction():\n    context.run_migrations()\n", encoding="utf-8")
    (tmp_path / "script.py.mako").write_text("", encoding="utf-8")
    for rev, down in (("base", None), ("left", "base"), ("right", "base")):
        (versions / f"{rev}.py").write_text(
            f"revision = {rev!r}\ndown_revision = {down!r}\nbranch_labels = None\ndepends_on = None\n"
            f"def upgrade():\n    from alembic import op\n    op.execute('CREATE TABLE t_{rev} (id integer)')\n"
            "def downgrade():\n    pass\n", encoding="utf-8")


def test_boot_refuses_a_chain_with_more_than_one_head(monkeypatch, tmp_path):
    """`upgrade heads` applied parallel branches silently in an order alembic chose;
    boot now upgrades to the single `head` and refuses a forked chain outright."""
    from alembic.config import Config
    from alembic.util.exc import CommandError
    from sqlalchemy import create_engine, inspect

    _two_head_chain(tmp_path)

    def config(_):
        cfg = Config()
        cfg.set_main_option("script_location", str(tmp_path))
        return cfg

    monkeypatch.setattr(module, "Config", config)
    engine = create_engine("sqlite://")
    with engine.connect() as connection:
        with pytest.raises(CommandError, match="[Mm]ultiple head"):
            module.migrate(connection)
        assert not {"t_left", "t_right"} & set(inspect(connection).get_table_names())
