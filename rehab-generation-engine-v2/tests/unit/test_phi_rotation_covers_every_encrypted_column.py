"""Key rotation re-encrypts every encrypted column and never declares V1 removable early (DA-6).

Before: scripts/rotate_phi_encryption.py rotated a hand-written list of two
tables (patients, users), five of whose patient columns no longer exist, and
then printed "Safe to remove ENCRYPTION_KEY_V1" -- after which every engine job,
call, checkpoint and media blob (and every other encrypted column) would have
been unreadable.
"""

from __future__ import annotations

import importlib.util
import pathlib
import sys

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine

from app.core.encryption import EncryptedJSON, EncryptedText

_SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "rotate_phi_encryption.py"


def _script():
    spec = importlib.util.spec_from_file_location("rotate_phi_encryption", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)  # importing must not run the rotation
    return module


def test_the_rotation_set_is_every_encrypted_column_of_the_models():
    import app.models  # noqa: F401
    from app.db.database import Base

    names = {f"{c.table}.{c.column}" for c in _script().encrypted_columns(Base.metadata)}
    for required in (
        "plan_generation_calls.request_json",
        "plan_generation_calls.response_json",
        "plan_generation_calls.provider_observation_json",
        "plan_generation_jobs.request_payload",
        "plan_generation_jobs.result_json",
        "plan_generation_jobs.candidate_checkpoint_json",
        "plan_generation_jobs.failure_trace_json",
        "plan_generation_jobs.original_result_json",
        "plan_generation_media.content_base64",
        "rehab_plans.diagnosis",
        "patients.diagnosis",
        "users.encrypted_full_name",
    ):
        assert required in names, required
    assert len(names) > 40, len(names)


def _fixture_db(v1):
    md = MetaData()
    jobs = Table("jobs", md, Column("id", String(36), primary_key=True), Column("blob", EncryptedJSON))
    receipts = Table(
        "receipts",
        md,
        Column("clinic_id", Integer, primary_key=True),
        Column("key", String(8), primary_key=True),
        Column("note", EncryptedText),
    )
    engine = create_engine("sqlite://")
    md.create_all(engine)
    with engine.begin() as c:
        for i in range(250):  # more than two batches
            c.execute(jobs.insert().values(id=f"j{i:03d}", blob=None))
            c.exec_driver_sql("UPDATE jobs SET blob = ? WHERE id = ?", (v1.encrypt(b'{"a":1}'), f"j{i:03d}"))
        for i in range(3):
            c.exec_driver_sql(
                "INSERT INTO receipts (clinic_id, key, note) VALUES (?, ?, ?)",
                (1, f"k{i}", v1.encrypt(b"note").decode()),
            )
    return md, engine, jobs, receipts


def test_every_value_moves_to_v2_and_v1_is_declared_removable_only_after_verification():
    script = _script()
    v1, v2 = Fernet(Fernet.generate_key()), Fernet(Fernet.generate_key())
    md, engine, jobs, receipts = _fixture_db(v1)
    out: list[str] = []
    assert script.rotate_all(engine, script.encrypted_columns(md), v1, v2, out=out.append) is True
    assert out[-1] == "SAFE TO REMOVE ENCRYPTION_KEY_V1"
    with engine.connect() as c:
        raw = c.exec_driver_sql("SELECT blob FROM jobs").scalars().all()
        notes = c.exec_driver_sql("SELECT note FROM receipts").scalars().all()
    assert len(raw) == 250 and all(v2.decrypt(bytes(b)) == b'{"a":1}' for b in raw)
    assert all(v2.decrypt(n.encode()) == b"note" for n in notes)
    # Idempotent: a second run rotates nothing and still verifies.
    out.clear()
    assert script.rotate_all(engine, script.encrypted_columns(md), v1, v2, out=out.append) is True


def test_a_value_neither_key_reads_blocks_the_removal_of_v1():
    script = _script()
    v1, v2 = Fernet(Fernet.generate_key()), Fernet(Fernet.generate_key())
    md, engine, _jobs, _receipts = _fixture_db(v1)
    with engine.begin() as c:
        c.exec_driver_sql(
            "UPDATE receipts SET note = ? WHERE key = 'k1'",
            (Fernet(Fernet.generate_key()).encrypt(b"x").decode(),),
        )
    out: list[str] = []
    assert script.rotate_all(engine, script.encrypted_columns(md), v1, v2, out=out.append) is False
    text = "\n".join(out)
    assert "SAFE TO REMOVE" not in text
    assert "DO NOT remove ENCRYPTION_KEY_V1" in text
    assert "receipts.note: 1" in text
