"""Historical reservations survive migration; new stable identities are unique.

The rows use evaluation-run keys (`eval:<run_id>`): since v1150 a call must belong to an
existing job, and only an evaluation run legitimately has none.
"""
import sys

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from tests.migrations.test_schema_drift_gate import _PG_TEST_URL, _run, _throwaway_migrated_db

pytestmark = pytest.mark.skipif(not _PG_TEST_URL, reason="requires disposable PostgreSQL")


def test_reservation_identity_migration_roundtrip_preserves_legacy_rows():
    with _throwaway_migrated_db() as (url, _):
        engine = create_engine(url)
        try:
            with engine.begin() as db:
                for _ in range(2):
                    db.execute(text("INSERT INTO plan_generation_calls(job_id,stage,call_index) VALUES ('eval:legacy-duplicate','fixture',0)"))
                db.execute(text("INSERT INTO plan_generation_calls(job_id,stage,call_index,reservation_token) VALUES ('eval:new-call','fixture',0,:token)"), {"token":"a" * 32})
            with engine.begin() as db:
                with pytest.raises(IntegrityError):
                    db.execute(text("INSERT INTO plan_generation_calls(job_id,stage,call_index,reservation_token) VALUES ('eval:other-call','fixture',0,:token)"), {"token":"a" * 32})
            for command, target in (("downgrade","v1147_registry_media_content_review"),("upgrade","head")):
                result = _run([sys.executable,"-m","alembic",command,target],url)
                assert result.returncode == 0, result.stdout + result.stderr
                with engine.connect() as db:
                    assert db.execute(text("SELECT count(*) FROM plan_generation_calls")).scalar() == 3
            with engine.connect() as db:
                assert db.execute(text("SELECT count(*) FROM plan_generation_calls WHERE reservation_token IS NULL")).scalar() == 3
        finally:
            engine.dispose()
