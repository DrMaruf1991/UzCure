"""Real isolated PostgreSQL lock and process behavior; no clinical stage execution."""
import multiprocessing as mp
import os,time,uuid
from contextlib import contextmanager
import pytest
from sqlalchemy import create_engine,text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool
from app.db.bootstrap_lock import bootstrap_lock,BOOTSTRAP_LOCK_ID

# The gate database's server, like every PostgreSQL test (F-07). This module read its own
# BOOTSTRAP_TEST_DATABASE_URL, which no gate sets, and pinned one preview container's host,
# so both tests skipped on every run. Each test works in a database it creates and drops on
# that server (the gate role needs CREATEDB).
URL=os.getenv('TEST_DATABASE_URL')
pytestmark=pytest.mark.skipif(not URL,reason='needs TEST_DATABASE_URL (PostgreSQL)')

@contextmanager
def disposable_database():
    base=make_url(URL)
    from tests.conftest import _is_forbidden_test_db
    assert not _is_forbidden_test_db(URL), 'a dedicated test database server only'
    assert base.get_backend_name()=='postgresql' and 'test' in (base.database or '')
    admin=create_engine(base,poolclass=NullPool,isolation_level='AUTOCOMMIT')
    name='bootstrap_probe_'+uuid.uuid4().hex
    with admin.connect() as c:c.execute(text('CREATE DATABASE '+name))
    url=base.set(database=name).render_as_string(hide_password=False)
    try:yield url
    finally:
        with admin.connect() as c:c.execute(text('DROP DATABASE '+name+' WITH (FORCE)'))
        admin.dispose()


def boot_process(url,who,ready,release,results):
    from app.scripts.bootstrap import bootstrap
    engine=create_engine(url,poolclass=NullPool)
    def stage(name,args):
        with engine.begin() as c:c.execute(text('INSERT INTO boot_events(who,stage) VALUES (:w,:s)'),{'w':who,'s':name})
        if name=='app.scripts.cleanup_duplicate_current_plans' and who=='first':
            ready.set()
            if not release.wait(15):raise RuntimeError('test release not received')
    try:
        with engine.connect() as c:
            bootstrap(c,runner=stage,migrator=lambda actual:stage('alembic',()))
        results.put((who,'ok'))
    except BaseException as exc:results.put((who,type(exc).__name__))
    finally:engine.dispose()


def test_two_process_boots_do_not_interleave_and_standalone_migration_waits():
    with disposable_database() as url:
        engine=create_engine(url,poolclass=NullPool)
        with engine.begin() as c:c.execute(text('CREATE TABLE boot_events(id serial,who text,stage text)'))
        ctx=mp.get_context('spawn');ready=ctx.Event();release=ctx.Event();results=ctx.Queue()
        first=ctx.Process(target=boot_process,args=(url,'first',ready,release,results))
        second=ctx.Process(target=boot_process,args=(url,'second',ready,release,results))
        first.start()
        try:
            assert ready.wait(15)
            second.start()
            deadline=time.monotonic()+10
            while True:
                with engine.connect() as c:
                    waiting=c.execute(text("SELECT count(*) FROM pg_locks WHERE locktype='advisory' AND objid=:k AND NOT granted"),{'k':BOOTSTRAP_LOCK_ID}).scalar_one()
                if waiting:break
                if time.monotonic()>deadline:pytest.fail('Second process did not wait on coordinator')
                time.sleep(.02)
            with engine.connect() as c:
                assert not c.execute(text('SELECT pg_try_advisory_lock(:k)'),{'k':BOOTSTRAP_LOCK_ID}).scalar_one()
                assert c.execute(text("SELECT count(*) FROM boot_events WHERE who='second'")).scalar_one()==0
            release.set();first.join(15);second.join(15)
            assert first.exitcode==0 and second.exitcode==0
            assert {results.get(timeout=2),results.get(timeout=2)}=={('first','ok'),('second','ok')}
            with engine.connect() as c:
                rows=c.execute(text('SELECT who FROM boot_events ORDER BY id')).scalars().all()
                assert rows==sorted(rows) and set(rows)=={'first','second'}
        finally:
            release.set()
            for child in (first,second):
                if child.is_alive():child.terminate();child.join(5)
            engine.dispose()


def test_alembic_reentrant_lock_keeps_outer_ownership_and_releases_on_failure(monkeypatch):
    from alembic import command
    from alembic.config import Config
    with disposable_database() as url:
        monkeypatch.setenv('DATABASE_URL',url)
        monkeypatch.setenv('MIGRATION_LOCK_TIMEOUT','300ms')
        engine=create_engine(url,poolclass=NullPool)
        with engine.connect() as owner,engine.connect() as contender:
            with pytest.raises(ValueError,match='synthetic after migration'):
                with bootstrap_lock(owner):
                    root=os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
                    cfg=Config(os.path.join(root,'alembic.ini'));cfg.set_main_option('script_location',os.path.join(root,'alembic'))
                    cfg.attributes['connection']=owner
                    command.current(cfg)  # Executes the actual Alembic env on owner.
                    assert not owner.in_transaction()
                    assert not contender.execute(text('SELECT pg_try_advisory_lock(:k)'),{'k':BOOTSTRAP_LOCK_ID}).scalar_one()
                    contender.rollback()
                    raise ValueError('synthetic after migration')
            assert contender.execute(text('SELECT pg_try_advisory_lock(:k)'),{'k':BOOTSTRAP_LOCK_ID}).scalar_one()
            contender.execute(text('SELECT pg_advisory_unlock(:k)'),{'k':BOOTSTRAP_LOCK_ID});contender.commit()
            assert not owner.in_transaction()
        engine.dispose()
