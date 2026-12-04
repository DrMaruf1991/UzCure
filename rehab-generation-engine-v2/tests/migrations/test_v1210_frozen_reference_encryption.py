"""Exercise the real owner-seed writer without an app database or provider calls.

SQLite tables here test persisted ciphertext, not PostgreSQL RLS/migrations.
The live decorator is loaded separately to avoid sharing its key cache.
"""
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace

from cryptography.fernet import Fernet, InvalidToken
import pytest
import sqlalchemy as sa

ROOT = Path(__file__).resolve().parents[2]


def load(relative, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def seed_db(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("ENCRYPTION_KEY_V1", Fernet.generate_key().decode())
    monkeypatch.delenv("ENCRYPTION_KEY_V2", raising=False)
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        for name, columns in {
            "resources": "id TEXT PRIMARY KEY, scope_key TEXT, clinic_id INTEGER, source_id TEXT, dataset_id TEXT, resource_id TEXT, resource_version TEXT, source_uri_sha256 TEXT, content_sha256 TEXT, created_by INTEGER, created_at TEXT, owner_manifest_sha256 TEXT",
            "grants": "id TEXT PRIMARY KEY, resource_id TEXT, scope_key TEXT, clinic_id INTEGER, current_revision INTEGER",
            "revisions": "grant_id TEXT, revision INTEGER, scope_key TEXT, clinic_id INTEGER, snapshot TEXT, authority_basis TEXT, evidence_reference TEXT, evidence_sha256 TEXT, reviewed_by INTEGER, recorded_by INTEGER, reviewed_at TEXT, PRIMARY KEY (grant_id, revision)",
            "events": "id TEXT PRIMARY KEY, grant_id TEXT, revision INTEGER, scope_key TEXT, clinic_id INTEGER, actor_id INTEGER, recorded_at TEXT, event_kind TEXT, reason_reference TEXT",
        }.items():
            conn.exec_driver_sql(f"CREATE TABLE source_permission_{name} ({columns})")
        yield conn, load("alembic/versions/v1210_owner_approved_sources.py", "owner_migration_test")
    engine.dispose()


def references(conn):
    return {
        "evidence": conn.exec_driver_sql("SELECT grant_id, evidence_reference FROM source_permission_revisions ORDER BY grant_id").all(),
        "reason": conn.exec_driver_sql("SELECT grant_id, reason_reference FROM source_permission_events ORDER BY grant_id").all(),
    }


@pytest.mark.parametrize("rotation", [False, True])
def test_actual_seed_ciphertext_is_readable_by_live_type_and_active_key(seed_db, monkeypatch, rotation):
    conn, migration = seed_db
    old_key, active_key = Fernet.generate_key(), Fernet.generate_key()
    monkeypatch.setenv("ENCRYPTION_KEY_V1", old_key.decode())
    if rotation:
        monkeypatch.setenv("ENCRYPTION_KEY_V2", active_key.decode())
    else:
        active_key = old_key
    migration._record_owner_decision(conn)
    manifest = migration._frozen()
    expected = {r["grant_id"]: r["evidence_reference"] for r in manifest.ROWS}
    live = load("app/core/encryption.py", "isolated_live_reference_encryption")
    for kind, rows in references(conn).items():
        assert len(rows) == len(expected)
        column = "evidence_reference" if kind == "evidence" else "reason_reference"
        table = "revisions" if kind == "evidence" else "events"
        typed = sa.table("source_permission_" + table, sa.column("grant_id"), sa.column(column, live.EncryptedText()))
        decoded = dict(conn.execute(sa.select(typed.c.grant_id, typed.c[column])).all())
        for grant_id, ciphertext in rows:
            plaintext = expected[grant_id] if kind == "evidence" else "owner decision 2026-10-09: " + manifest.DIGEST
            assert ciphertext != plaintext
            assert Fernet(active_key).decrypt(ciphertext.encode()).decode() == plaintext
            assert decoded[grant_id] == plaintext
            if rotation:
                with pytest.raises(InvalidToken):
                    Fernet(old_key).decrypt(ciphertext.encode())


def test_missing_production_key_fails_before_any_owner_rows(seed_db, monkeypatch):
    conn, migration = seed_db
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("ENCRYPTION_KEY_V1", raising=False)
    with pytest.raises(ValueError, match="ENCRYPTION_KEY_V1"):
        migration._record_owner_decision(conn)
    for name in ("resources", "grants", "revisions", "events"):
        assert conn.exec_driver_sql(f"SELECT count(*) FROM source_permission_{name}").scalar_one() == 0


def test_repeated_seed_preserves_existing_rows_and_ciphertext(seed_db):
    conn, migration = seed_db
    migration._record_owner_decision(conn)
    before = {name: conn.exec_driver_sql(f"SELECT * FROM source_permission_{name}").all()
              for name in ("resources", "grants", "revisions", "events")}
    migration._record_owner_decision(conn)
    for name, rows in before.items():
        assert rows
        assert conn.exec_driver_sql(f"SELECT * FROM source_permission_{name}").all() == rows


def test_seed_is_independent_of_future_live_encryption_changes(seed_db, monkeypatch):
    conn, migration = seed_db

    def changed_live_decorator():
        raise AssertionError("Historical migration consulted live encryption")

    monkeypatch.setitem(sys.modules, "app.core.encryption", SimpleNamespace(EncryptedText=changed_live_decorator))
    migration._record_owner_decision(conn)
    assert len(references(conn)["evidence"]) == len(migration._frozen().ROWS)
