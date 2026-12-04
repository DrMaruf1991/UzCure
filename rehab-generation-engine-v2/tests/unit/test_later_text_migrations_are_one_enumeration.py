"""The text migrations after v1143 are enumerated once (exercise_text_catalogue.LATER_CORRECTIONS).

Candidate 45 (5eacfff2) failed its full host gate on 2026-10-18 04:37 UTC: 20,294 passed, 3 failed,
all in the host's tests/unit/test_reviewed_exercise_text.py as patched by
host-integration/reviewed-text-chain-host-tests.patch. The patch carried its own list of the later
text migrations (v1156, v1185) while the catalogue already composed v1226/v1227 (candidate 42), and
the host's two English tests asserted that the review never changes English, which the owner-directed
metric corrections (Fable F3) made false. Two copies of one fact, one stale, and an invariant stated
wider than the rule it protected. This file proves the single enumeration, that every listed revision
exists and pins the listed file, that the English corrections are recorded with their exact shipped
wording, that the whole chain runs on SQLAlchemy Core from a v1142 database to a registry the deploy
integrity gate accepts, and that the host patch derives the list instead of copying it.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.core import exercise_text_catalogue as catalogue
from app.scripts.check_canonical_registry_integrity import inspect_name_integrity, inspect_reviewed_text

ROOT = Path(__file__).resolve().parents[2]
REVIEWED = catalogue.reviewed_exercise_text()
PREVIOUS = json.loads((ROOT / "alembic/data/registry_text_v1142.json").read_text(encoding="utf-8"))
V1141 = json.loads((ROOT / "alembic/data/registry_instructions_v1141.json").read_text(encoding="utf-8"))
REPAIRS = json.loads((ROOT / "alembic/data/registry_instruction_repairs_v1142.json").read_text(encoding="utf-8"))
SHIPPED_EN = {eid: {**V1141[eid], **REPAIRS.get(eid, {})}["en"] for eid in V1141}


def _load(revision: str, conn=None):
    path = ROOT / "alembic/versions" / f"{revision}.py"
    spec = importlib.util.spec_from_file_location(revision, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if conn is not None:
        module.op = Operations(MigrationContext.configure(conn))
    return module


def _file_rows(filename: str) -> dict:
    return json.loads((catalogue.CATALOGUE_PATH.parent / filename).read_text(encoding="utf-8"))


# ------------------------------------------------------------------ the enumeration


def test_every_listed_revision_exists_pins_the_listed_file_and_corrects_exactly_its_rows():
    assert catalogue.later_text_revisions() == tuple(r for r, _, _ in catalogue.LATER_CORRECTIONS)
    for revision, filename, sha256 in catalogue.LATER_CORRECTIONS:
        module = _load(revision)
        assert module.revision == revision
        pinned = getattr(module, "CORRECTIONS_SHA256", None) or getattr(module, "DATA_SHA256", None)
        assert pinned == sha256 == hashlib.sha256((catalogue.CATALOGUE_PATH.parent / filename).read_bytes()).hexdigest(), revision
        assert set(module.corrections()) == set(_file_rows(filename)), revision
        assert set(module.corrections()) <= set(REVIEWED), revision


def test_the_revisions_are_in_chain_order_and_each_corrects_something():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    (head,) = script.get_heads()
    chain = [rev.revision for rev in script.iterate_revisions(head, "base")][::-1]  # base ... head
    listed = catalogue.later_text_revisions()
    positions = [chain.index(revision) for revision in listed]
    assert positions == sorted(positions), listed
    assert chain.index("v1143_reviewed_exercise_text") < positions[0]
    for revision, filename, _ in catalogue.LATER_CORRECTIONS:
        assert _file_rows(filename), revision


# ------------------------------------------------------------------ the English corrections


def test_english_corrections_are_recorded_with_their_exact_shipped_wording():
    corrected = catalogue.english_corrections()
    expected = {
        eid
        for _, filename, _ in catalogue.LATER_CORRECTIONS
        for eid, fields in _file_rows(filename).items()
        if "before" in fields and "after" in fields
    }
    assert set(corrected) == expected and expected
    for eid, pair in corrected.items():
        assert pair["before"] == SHIPPED_EN[eid] == PREVIOUS[eid]["instructions"]["en"], eid
        assert REVIEWED[eid]["instructions"]["en"] == pair["after"] != pair["before"], eid
    for eid, entry in REVIEWED.items():
        if eid not in corrected:
            assert entry["instructions"]["en"] == SHIPPED_EN[eid], eid
        assert entry["name"]["en"] == PREVIOUS[eid]["name"]["en"], eid


# ------------------------------------------------------------------ the chain on SQLAlchemy Core


@pytest.fixture
def connection():
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE exercise_library (exercise_id TEXT PRIMARY KEY, display_name JSON, instructions JSON)"
        )
        table = _load("v1143_reviewed_exercise_text")._table()
        rows = []
        for eid, prev in PREVIOUS.items():
            n = prev["name"]
            rows.append({
                "exercise_id": eid,
                "display_name": {"en": n["en"], "ru": n["ru"], "uz": n["uz-Latn"], "uz-Latn": n["uz-Latn"], "uz-Cyrl": n["uz-Cyrl"]},
                "instructions": dict(prev["instructions"]),
            })
        rows.append({"exercise_id": "DOCTOR_ADDITION", "display_name": {"en": "Keep"}, "instructions": {"en": "Keep"}})
        conn.execute(table.insert(), rows)
        yield conn
    engine.dispose()


def _read(conn):
    table = _load("v1143_reviewed_exercise_text")._table()
    return {
        r[0]: (r[1], r[2])
        for r in conn.execute(sa.select(table.c.exercise_id, table.c.display_name, table.c.instructions)).all()
    }


def _rows(state):
    return [SimpleNamespace(exercise_id=e, display_name=d, instructions=i) for e, (d, i) in state.items()]


def test_the_whole_chain_reaches_the_reviewed_text_on_the_test_database_and_downgrades_back(connection):
    v1143 = _load("v1143_reviewed_exercise_text", connection)
    start = _read(connection)
    assert inspect_reviewed_text(_rows(start), REVIEWED)
    v1143.upgrade()
    later = [_load(revision, connection) for revision in catalogue.later_text_revisions()]
    # after v1143 alone the gate refuses exactly the rows the later revisions correct ...
    refused = {e["id"] for e in inspect_reviewed_text(_rows(_read(connection)), REVIEWED)}
    assert refused == {eid for m in later for eid in m.corrections()}
    # ... and accepts the registry once the whole chain has run, as at deploy
    for module in later:
        module.upgrade()
        module.upgrade()  # idempotent
    after = _read(connection)
    assert inspect_reviewed_text(_rows(after), REVIEWED) == []
    assert inspect_name_integrity(_rows(after), set(REVIEWED)) == []
    for eid, pair in catalogue.english_corrections().items():
        assert after[eid][1]["en"] == pair["after"], eid
    assert after["DOCTOR_ADDITION"] == start["DOCTOR_ADDITION"]
    for module in reversed(later):
        module.downgrade()
    v1143.downgrade()
    assert _read(connection) == start


# ------------------------------------------------------------------ the host patch derives, never copies


def test_the_host_patch_reads_the_enumeration_from_the_catalogue():
    patch = (ROOT / "host-integration/reviewed-text-chain-host-tests.patch").read_text(encoding="utf-8")
    assert "+LATER_TEXT_MIGRATIONS = later_text_revisions()" in patch
    assert not re.search(r"^\+LATER_TEXT_MIGRATIONS = \($", patch, re.M), "the patch carries its own list again"
    assert "+    english_corrections," in patch and "+    later_text_revisions," in patch
    for revision in catalogue.later_text_revisions():
        assert f'"{revision}"' not in patch, revision
