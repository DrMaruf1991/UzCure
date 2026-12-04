"""v1156 (RG-11): the reviewed corrections change only the Latin words, pass the script and language
detectors, apply only over the shipped text, and reverse exactly. Real SQLite exercise_library rows."""
import importlib.util
import json
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text

from app.features.plan_generation.domain import PlanLanguage
from app.features.plan_generation.infrastructure.language_check import (
    mixed_script_words,
    observed_script,
    undeclared_prose_words,
)

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "alembic" / "versions" / "v1156_registry_cyrillic_text_without_latin_prose.py"


def _migration():
    spec = importlib.util.spec_from_file_location("v1156", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CORRECTIONS = _migration().corrections()
PAIRS = [
    (eid, field, locale, shipped, reviewed)
    for eid, fields in CORRECTIONS.items()
    for field, locales in fields.items()
    for locale, (shipped, reviewed) in locales.items()
]


def test_fourteen_texts_in_nine_exercises():
    assert len(PAIRS) == 14 and len(CORRECTIONS) == 9


@pytest.mark.parametrize("eid, field, locale, shipped, reviewed", PAIRS)
def test_each_correction_passes_the_detectors_and_keeps_every_number(eid, field, locale, shipped, reviewed):
    assert observed_script(reviewed) == "cyrillic", (eid, locale)
    assert not undeclared_prose_words(reviewed), (eid, locale, undeclared_prose_words(reviewed))
    assert not mixed_script_words(reviewed), (eid, locale)
    if locale == "uz-Cyrl":
        assert not set("ыщ") & set(reviewed.lower())
    digits = lambda t: sorted(ch for ch in t if ch.isdigit())  # noqa: E731
    assert digits(reviewed) == digits(shipped), "no number may change"


def _db(rows):
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE exercise_library (exercise_id TEXT PRIMARY KEY, display_name JSON, instructions JSON)"))
        for eid, names, instructions in rows:
            conn.execute(
                text("INSERT INTO exercise_library VALUES (:e, :n, :i)"),
                {"e": eid, "n": json.dumps(names, ensure_ascii=False), "i": json.dumps(instructions, ensure_ascii=False)},
            )
    return engine


def _run(conn, fn):
    migration = _migration()
    migration.op = Operations(MigrationContext.configure(conn))
    getattr(migration, fn)()


def test_upgrade_replaces_shipped_text_keeps_edits_and_downgrade_restores():
    catalogue = json.loads((ROOT / "alembic" / "data" / "registry_exercise_text_v1143.json").read_text(encoding="utf-8"))
    rows = []
    for eid in CORRECTIONS:
        names = dict(catalogue[eid]["name"])
        instructions = dict(catalogue[eid]["instructions"])
        if eid == "WH_PF_KNACK_001":
            instructions["ru"] = "doctor-edited text"  # an edit since v1143 is kept
        rows.append((eid, names, instructions))
    engine = _db(rows)
    with engine.begin() as conn:
        _run(conn, "upgrade")
        stored = {r[0]: (json.loads(r[1]), json.loads(r[2])) for r in conn.execute(text("SELECT * FROM exercise_library"))}
        for eid, field, locale, shipped, reviewed in PAIRS:
            value = stored[eid][0 if field == "name" else 1][locale]
            expected = "doctor-edited text" if eid == "WH_PF_KNACK_001" else reviewed
            assert value == expected, (eid, field, locale)
        assert stored["CP_FMS_TAI_CHI_001"][1]["en"] == catalogue["CP_FMS_TAI_CHI_001"]["instructions"]["en"]
        _run(conn, "upgrade")  # idempotent
        _run(conn, "downgrade")
        restored = {r[0]: (json.loads(r[1]), json.loads(r[2])) for r in conn.execute(text("SELECT * FROM exercise_library"))}
    assert restored == {eid: (names, instructions) for eid, names, instructions in rows}
