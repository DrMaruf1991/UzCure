import importlib.util
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.core.exercise_locale import incomplete_translations
from app.scripts.check_canonical_registry_integrity import inspect_instruction_completeness

ROOT = Path(__file__).resolve().parents[2]
V1141 = json.loads((ROOT / "alembic/data/registry_instructions_v1141.json").read_text(encoding="utf-8"))
REPAIRS = json.loads((ROOT / "alembic/data/registry_instruction_repairs_v1142.json").read_text(encoding="utf-8"))
REPAIRED = {**V1141, **{eid: {**V1141[eid], **locales} for eid, locales in REPAIRS.items()}}
CYRILLIC = re.compile(r"[А-Яа-яЁёЎўҚқҒғҲҳ]")
# The kinds of defect v1142 set out to repair. v1143 added Uzbek-parity,
# apostrophe-letter and before/until rules that v1142 text predates; those are
# enforced on the reviewed catalogue in test_reviewed_exercise_text.py.
V1142_KINDS = {"truncated_instruction", "dropped_sentences", "dropped_number",
               "uzbek_seconds_as_number", "latin_apostrophe_in_cyrillic"}


# The one v1142 defect its own number rule could not see: "50,000" platelets in
# Russian and Uzbek, where the comma is the decimal mark, so it read as fifty.
# The corrected rule catches it; v1143 writes 50 000.
V1142_THOUSANDS_DEFECT = {("MSK_ONCO_FATIGUE_001", "dropped_number", locale) for locale in ("ru", "uz-Latn", "uz-Cyrl")}


def v1142_scope(errors):
    return [
        e for e in errors
        if e["kind"] in V1142_KINDS and (e["id"], e["kind"], e["language"]) not in V1142_THOUSANDS_DEFECT
    ]


def test_the_corrected_number_rule_finds_the_v1142_thousands_defect_and_v1143_fixes_it():
    from app.core.exercise_text_catalogue import reviewed_exercise_text

    found = {(e["id"], e["kind"], e["language"]) for e in inspect_instruction_completeness(rows(REPAIRED))}
    assert V1142_THOUSANDS_DEFECT <= found
    reviewed = {eid: e["instructions"] for eid, e in reviewed_exercise_text().items()}
    assert inspect_instruction_completeness(rows(reviewed)) == []


def migration():
    spec = importlib.util.spec_from_file_location(
        "repair_instruction_migration",
        ROOT / "alembic/versions/v1142_repair_truncated_instructions.py",
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def rows(catalogue):
    return [SimpleNamespace(exercise_id=eid, instructions=values) for eid, values in catalogue.items()]


def test_the_shipped_catalogue_reproduces_the_abridged_translations():
    errors = v1142_scope(inspect_instruction_completeness(rows(V1141)))
    found = {(e["id"], e["language"], e["kind"]) for e in errors}
    assert ("SHLD_SCAP_WALL_SLIDE_001", "ru", "truncated_instruction") in found
    assert ("HIP_OA_SIT_STAND_001", "ru", "dropped_sentences") in found
    assert ("HIP_OA_SIT_STAND_001", "uz-Latn", "uzbek_seconds_as_number") in found
    assert ("GER_OSTEO_BACK_EXT_001", "uz-Cyrl", "uzbek_seconds_as_number") in found
    assert {e["id"] for e in errors} <= set(REPAIRS)


def test_after_the_repair_every_translation_carries_the_whole_instruction():
    assert len(REPAIRED) == 2461
    assert v1142_scope(inspect_instruction_completeness(rows(REPAIRED))) == []


def test_repairs_touch_only_translations_and_change_them():
    for eid, locales in REPAIRS.items():
        assert eid in V1141
        expected = {"ru", "uz-Latn", "uz-Cyrl"} | ({"en"} if eid == "KNEE_TKA_STAIR_TRAIN_001" else set())
        assert set(locales) == expected, eid
        assert any(text != V1141[eid][locale] for locale, text in locales.items()), eid


def test_knee_replacement_stairs_lead_up_with_the_non_surgical_leg():
    assert "Step up: lead with surgical leg" in V1141["KNEE_TKA_STAIR_TRAIN_001"]["en"]
    stairs = REPAIRED["KNEE_TKA_STAIR_TRAIN_001"]
    assert stairs["en"].startswith("Step up: lead with non-surgical leg. Step down: lead with surgical leg.")
    assert stairs["ru"].startswith("Подъём: шагайте первой неоперированной ногой. Спуск: шагайте первой оперированной ногой.")
    assert "chiqishda birinchi bo‘lib operatsiya qilinmagan" in stairs["uz-Latn"]
    assert "чиқишда биринчи бўлиб операция қилинмаган" in stairs["uz-Cyrl"]


def test_each_locale_is_written_in_its_own_script():
    for eid, locales in REPAIRS.items():
        assert CYRILLIC.search(locales["ru"]), eid
        assert CYRILLIC.search(locales["uz-Cyrl"]), eid
        assert not CYRILLIC.search(locales["uz-Latn"]), eid
        assert all(value == value.strip() and "\n" not in value for value in locales.values()), eid


@pytest.mark.parametrize(
    "instructions,expected",
    [
        ({"en": "Back to wall. Slow return.", "ru": "Спиной к стене. Руки прижаты к стене в"}, {("ru", "truncated_instruction")}),
        ({"en": "Sit on chair. Stand up. Sit slowly (3 sec).", "uz-Latn": "Turing. Sekin oʻtiring (3 soniya)."}, {("uz-Latn", "dropped_sentences")}),
        ({"en": "Hold 5s. Lower.", "uz-Cyrl": "5 сон. Туширинг."}, {("uz-Cyrl", "uzbek_seconds_as_number")}),
        ({"en": "Hold 30s. Repeat 10 times.", "ru": "Удерживайте 30 сек. Повторите."}, {("ru", "dropped_number")}),
        ({"en": "Change direction.", "uz-Cyrl": "Ё‘налишни ўзгартиринг."}, {("uz-Cyrl", "latin_apostrophe_in_cyrillic")}),
        ({"en": "Change direction.", "uz-Latn": "Yoʻnalishni oʻzgartiring."}, set()),
        ({"en": "Change direction.", "uz-Latn": "Yo‘nalishni o‘zgartiring."}, {("uz-Latn", "uzbek_latin_apostrophe")}),
        ({"en": "Change direction.", "uz-Latn": "Yo'nalishni o'zgartiring."}, {("uz-Latn", "uzbek_latin_apostrophe")}),
        ({"en": "Lift one foot 2 inches.", "ru": "Поднимите одну стопу на 5 см."}, set()),
        ({"en": "Hold 3s. Return.", "ru": "Удерживайте 3 сек. Вернитесь."}, set()),
        (None, set()),
        ({"ru": "Только перевод."}, set()),
    ],
)
def test_completeness_rule(instructions, expected):
    assert set(incomplete_translations(instructions)) == expected


def test_source_registry_carries_the_latest_reviewed_wording():
    """v1143 supersedes these repairs; the registry must carry the reviewed text, not v1142's."""
    from app.core.exercise_text_catalogue import reviewed_exercise_text
    from app.services.registries import get_all_registries

    registry = get_all_registries()
    reviewed = reviewed_exercise_text()
    for eid in REPAIRS:
        instructions = registry.get(eid, {}).get("instructions") or {}
        latest = reviewed[eid]["instructions"]
        if "en" in instructions:
            assert instructions["en"] == latest["en"], eid
        if "ru" in instructions:
            assert instructions["ru"] == latest["ru"], eid
        if "uz" in instructions:
            assert instructions["uz"] == latest["uz-Latn"], eid


def test_repair_file_is_pinned():
    import hashlib

    raw = (ROOT / "alembic/data/registry_instruction_repairs_v1142.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == migration().REPAIRS_SHA256


@pytest.fixture
def connection():
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        table = migration()._table()
        conn.exec_driver_sql("CREATE TABLE exercise_library (exercise_id TEXT PRIMARY KEY, instructions JSON)")
        conn.execute(
            table.insert(),
            [{"exercise_id": eid, "instructions": values} for eid, values in V1141.items()]
            + [{"exercise_id": "DOCTOR_ADDITION", "instructions": {"en": "Keep clinician text"}},
               {"exercise_id": "NULL_ROW", "instructions": None}],
        )
        yield conn
    engine.dispose()


def read(conn):
    table = migration()._table()
    return dict(conn.execute(sa.select(table.c.exercise_id, table.c.instructions)).all())


def bind(conn):
    module = migration()
    module.op = Operations(MigrationContext.configure(conn))
    return module


def test_upgrade_is_idempotent_touches_nothing_else_and_downgrade_restores(connection):
    module = bind(connection)
    before = read(connection)
    module.upgrade()
    module.upgrade()
    after = read(connection)
    for eid, values in after.items():
        assert values == REPAIRED.get(eid, before[eid]), eid
    module.downgrade()
    assert read(connection) == before


def test_clinician_edit_since_v1141_wins_on_upgrade_and_downgrade(connection):
    module = bind(connection)
    table = module._table()
    eid = "SHLD_SCAP_WALL_SLIDE_001"
    edited = {**V1141[eid], "ru": "Clinician revision", "de": "Extra locale"}
    connection.execute(table.update().where(table.c.exercise_id == eid).values(instructions=edited))
    module.upgrade()
    row = read(connection)[eid]
    assert row["ru"] == "Clinician revision"
    assert row["de"] == "Extra locale"
    assert row["uz-Latn"] == REPAIRS[eid]["uz-Latn"]
    module.downgrade()
    assert read(connection)[eid] == edited


def test_tampered_repair_file_is_refused(monkeypatch):
    module = migration()
    monkeypatch.setattr(module, "REPAIRS_SHA256", "0" * 64)
    with pytest.raises(ValueError, match="hash mismatch"):
        module._catalogues()
