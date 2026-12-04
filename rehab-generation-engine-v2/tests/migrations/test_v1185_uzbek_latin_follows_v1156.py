"""v1185: the Uzbek Latin text of each v1156 Cyrillic correction says the same words, so the stored row
passes the registry integrity gate after the whole chain; it changes nothing else, applies only over
the shipped text and reverses exactly. Real SQLite exercise_library rows, stored as the database
holds them (names carry `uz` mirroring `uz-Latn`)."""
import importlib.util
import json
from pathlib import Path

from sqlalchemy import create_engine, text

from app.core.exercise_locale import incomplete_translations, name_translation_problems
from alembic.migration import MigrationContext
from alembic.operations import Operations

ROOT = Path(__file__).resolve().parents[2]
VERSIONS = ROOT / "alembic" / "versions"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, VERSIONS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


V1156 = "v1156_registry_cyrillic_text_without_latin_prose"
V1185 = "v1185_uzbek_latin_follows_v1156"
CORRECTIONS = _load(V1185).corrections()


def test_six_texts_each_the_latin_twin_of_a_v1156_cyrillic_correction():
    v1156 = _load(V1156).corrections()
    assert sorted(CORRECTIONS) == sorted(
        eid for eid, fields in v1156.items() if any("uz-Cyrl" in locales for locales in fields.values())
    )
    for eid, fields in CORRECTIONS.items():
        for field, locales in fields.items():
            assert "uz-Cyrl" in v1156[eid][field], (eid, field)
            assert set(locales) == ({"uz-Latn", "uz"} if field == "name" else {"uz-Latn"})
            shipped, reviewed = locales["uz-Latn"]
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


def _run(conn, name, fn):
    migration = _load(name)
    migration.op = Operations(MigrationContext.configure(conn))
    getattr(migration, fn)()


def _rows(conn):
    return {
        eid: (json.loads(names), json.loads(instructions))
        for eid, names, instructions in conn.execute(text("SELECT exercise_id, display_name, instructions FROM exercise_library"))
    }


def _gate(rows):
    return [
        (eid, language, kind)
        for eid, (names, instructions) in rows.items()
        for language, kind in [*name_translation_problems(names), *incomplete_translations(instructions)]
    ]


def test_after_v1156_and_v1185_every_row_passes_the_gate_and_downgrade_restores():
    catalogue = json.loads((ROOT / "alembic" / "data" / "registry_exercise_text_v1143.json").read_text(encoding="utf-8"))
    rows = []
    for eid in CORRECTIONS:
        names = dict(catalogue[eid]["name"])
        names["uz"] = names["uz-Latn"]
        rows.append((eid, names, dict(catalogue[eid]["instructions"])))
    engine = _db(rows)
    with engine.begin() as conn:
        shipped = _rows(conn)
        assert _gate(shipped) == []
        _run(conn, V1156, "upgrade")
        assert _gate(_rows(conn)), "v1156 alone leaves the two Uzbek scripts saying different words"
        _run(conn, V1185, "upgrade")
        assert _gate(_rows(conn)) == []
        _run(conn, V1185, "upgrade")  # idempotent
        assert _gate(_rows(conn)) == []
        _run(conn, V1185, "downgrade")
        _run(conn, V1156, "downgrade")
        assert _rows(conn) == shipped


def test_an_edit_made_since_is_kept():
    catalogue = json.loads((ROOT / "alembic" / "data" / "registry_exercise_text_v1143.json").read_text(encoding="utf-8"))
    eid = "GER_FALL_TAI_CHI_001"
    instructions = dict(catalogue[eid]["instructions"])
    instructions["uz-Latn"] = "doctor-edited text"
    engine = _db([(eid, dict(catalogue[eid]["name"]), instructions)])
    with engine.begin() as conn:
        _run(conn, V1185, "upgrade")
        assert _rows(conn)[eid][1]["uz-Latn"] == "doctor-edited text"


def test_the_reviewed_catalogue_is_what_the_migration_chain_writes():
    """The deploy gate (inspect_reviewed_text) and provision_canonical_registry read
    app.core.exercise_text_catalogue: its text must equal each row after v1143, v1156 and v1185,
    name (stored shape, `uz` mirrors `uz-Latn`) and instructions, in every locale."""
    from app.core.exercise_text_catalogue import LOCALES, reviewed_display_name, reviewed_exercise_text

    catalogue = json.loads((ROOT / "alembic" / "data" / "registry_exercise_text_v1143.json").read_text(encoding="utf-8"))
    touched = sorted(set(_load(V1156).corrections()) | set(CORRECTIONS))
    rows = []
    for eid in touched:
        names = dict(catalogue[eid]["name"])
        names["uz"] = names["uz-Latn"]
        rows.append((eid, names, dict(catalogue[eid]["instructions"])))
    engine = _db(rows)
    with engine.begin() as conn:
        _run(conn, V1156, "upgrade")
        _run(conn, V1185, "upgrade")
        stored = _rows(conn)
    reviewed = reviewed_exercise_text()
    differs = [
        (eid, field, locale)
        for eid in touched
        for field, expected in (("name", reviewed_display_name(eid)), ("instructions", reviewed[eid]["instructions"]))
        for locale in (expected if field == "name" else LOCALES)
        if stored[eid][0 if field == "name" else 1].get(locale) != expected[locale]
    ]
    assert differs == []
