"""Retired plaintext plan storage cannot be recreated by ORM bootstrap."""
from sqlalchemy import create_engine, inspect
import app.models
from app.db.database import Base
from tests.fixture_schema import create_tables

def test_model_bootstrap_cannot_resurrect_retired_plaintext_plan_cache():
    engine = create_engine('sqlite:///:memory:')
    table = Base.metadata.tables.get('plan_generation_cache')
    if table is not None:
        create_tables(engine, [table])
    assert not inspect(engine).has_table('plan_generation_cache')
    engine.dispose()
