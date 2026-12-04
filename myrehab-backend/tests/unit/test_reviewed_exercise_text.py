"""v1143: every canonical exercise name and instruction matches across four languages.

The reviewed catalogue is the single source; these tests prove it is complete
and internally consistent, that every other copy (registry CSV, Python
registries) carries exactly its text, that migration v1143 moves a database to
it and back without touching anything else, and that the deploy gate fails on
any drift from it.
"""

import csv
import hashlib
import importlib.util
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.core.exercise_locale import (
    cyrillic_loanword_misspellings,
    incomplete_translations,
    name_translation_problems,
    russian_word_stems,
    uzbek_script_mismatches,
)
from app.core.exercise_text_catalogue import (
    CATALOGUE_PATH,
    CATALOGUE_SHA256,
    LOCALES,
    reviewed_display_name,
    reviewed_exercise_text,
)
from app.scripts.check_canonical_registry_integrity import (
    CATALOGUE_BASELINES,
    inspect_name_integrity,
    inspect_reviewed_text,
)

ROOT = Path(__file__).resolve().parents[2]
REVIEWED = reviewed_exercise_text()
PREVIOUS = json.loads((ROOT / "alembic/data/registry_text_v1142.json").read_text(encoding="utf-8"))
V1141 = json.loads((ROOT / "alembic/data/registry_instructions_v1141.json").read_text(encoding="utf-8"))
REPAIRS = json.loads((ROOT / "alembic/data/registry_instruction_repairs_v1142.json").read_text(encoding="utf-8"))
SHIPPED_INSTRUCTIONS = {eid: {**V1141[eid], **REPAIRS.get(eid, {})} for eid in V1141}
CSV_PATH = ROOT / "data/registry-import/exercise_registry_v5_2461.csv"
RUSSIAN = russian_word_stems(
    entry[field]["ru"] for entry in REVIEWED.values() for field in ("name", "instructions")
)


EXTENDED_NOT_SEEDED = {
    "PF_KEGEL_BASIC_001", "PF_KEGEL_QUICK_001", "PF_BRIDGE_PF_001", "PF_DIAPHRAGM_001",
    "AMP_PRONE_HIP_EXT_001", "AMP_SIT_STAND_001", "AMP_BALANCE_SINGLE_001", "AMP_RESIDUAL_DESENSIT_001",
    "DRV_REACTION_TIME_001", "DRV_VISUAL_SCAN_001",
}


def migration():
    spec = importlib.util.spec_from_file_location(
        "reviewed_text_migration", ROOT / "alembic/versions/v1143_reviewed_exercise_text.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def csv_rows():
    return list(csv.DictReader(io.StringIO(CSV_PATH.read_bytes().decode("utf-8-sig"), newline="")))


# -- the catalogue ------------------------------------------------------------


def test_catalogue_is_pinned_and_complete():
    assert hashlib.sha256(CATALOGUE_PATH.read_bytes()).hexdigest() == CATALOGUE_SHA256
    assert len(REVIEWED) == 2461
    for eid, entry in REVIEWED.items():
        for field in ("name", "instructions"):
            assert set(entry[field]) == set(LOCALES), (eid, field)
            assert all(isinstance(t, str) and t.strip() for t in entry[field].values()), (eid, field)


def test_english_is_the_shipped_english():
    """The review changed translations only; English is the source of truth."""
    names = {row["ExerciseID"]: row["NameEN"] for row in csv_rows()}
    assert set(REVIEWED) == set(SHIPPED_INSTRUCTIONS) == set(names)
    for eid, entry in REVIEWED.items():
        assert entry["instructions"]["en"] == SHIPPED_INSTRUCTIONS[eid]["en"], eid
        assert entry["name"]["en"] == names[eid], eid


def test_previous_catalogue_is_what_v1141_v1142_and_the_csv_shipped():
    """The migration may only replace text it can prove was the shipped text."""
    for eid, prev in PREVIOUS.items():
        assert prev["instructions"] == {k: SHIPPED_INSTRUCTIONS[eid][k] for k in LOCALES}, eid


def test_every_instruction_passes_every_completeness_rule():
    failures = {eid: incomplete_translations(e["instructions"]) for eid, e in REVIEWED.items()}
    assert {eid: p for eid, p in failures.items() if p} == {}


def test_every_name_is_complete_and_one_text_in_both_uzbek_scripts():
    failures = {eid: name_translation_problems(reviewed_display_name(eid)) for eid in REVIEWED}
    assert {eid: p for eid, p in failures.items() if p} == {}


def test_uzbek_cyrillic_is_the_uzbek_latin_word_for_word():
    for eid, entry in REVIEWED.items():
        for field in ("name", "instructions"):
            assert uzbek_script_mismatches(entry[field]["uz-Latn"], entry[field]["uz-Cyrl"]) == [], (eid, field)


def test_no_uzbek_cyrillic_loanword_departs_from_its_russian_spelling():
    for eid, entry in REVIEWED.items():
        for field in ("name", "instructions"):
            assert cyrillic_loanword_misspellings(entry[field]["uz-Cyrl"], RUSSIAN) == [], (eid, field)


def test_the_review_changed_translations_and_never_english():
    changed = sum(
        entry[field][locale] != PREVIOUS[eid][field][locale]
        for eid, entry in REVIEWED.items()
        for field in ("name", "instructions")
        for locale in ("ru", "uz-Latn", "uz-Cyrl")
    )
    assert changed > 0
    for eid in REVIEWED:
        for field in ("name", "instructions"):
            assert REVIEWED[eid][field]["en"] == PREVIOUS[eid][field]["en"], (eid, field)


# -- every copy carries exactly the catalogue text ------------------------------


def test_registry_csv_names_are_the_reviewed_names_and_the_csv_is_pinned():
    assert hashlib.sha256(CSV_PATH.read_bytes()).hexdigest() == CATALOGUE_BASELINES["exercise_registry_v5_2461.csv"]
    for row in csv_rows():
        name = REVIEWED[row["ExerciseID"]]["name"]
        assert (row["NameEN"], row["NameRU"], row["NameUZ"], row["NameUZCyrl"]) == (
            name["en"], name["ru"], name["uz-Latn"], name["uz-Cyrl"]
        ), row["ExerciseID"]


def test_python_registries_carry_the_reviewed_text():
    """The seeder and the cache fallback read these; they must not hold older wording."""
    from app.services.registries import get_all_registries

    from app.services.registry_index import get_all_exercises

    registry = get_all_registries()
    covered = [eid for eid in registry if eid in REVIEWED]
    # The ten extended-specialty entries (pelvic floor, amputee, driving) are not
    # canonical exercises: the seeder's source does not carry them, so they never
    # reach exercise_library or a patient. Pin that, so one that starts being
    # seeded must join the reviewed catalogue first.
    uncovered = sorted(set(registry) - set(REVIEWED))
    assert uncovered == sorted(EXTENDED_NOT_SEEDED)
    assert not set(uncovered) & set(get_all_exercises())
    assert set(get_all_exercises()) <= set(REVIEWED)
    for eid in covered:
        entry, reviewed = registry[eid], REVIEWED[eid]
        name = reviewed["name"]
        assert entry["display_name"] == {
            "en": name["en"], "ru": name["ru"], "uz": name["uz-Latn"], "uz-Cyrl": name["uz-Cyrl"]
        }, eid
        if "instructions" in entry:
            i = reviewed["instructions"]
            assert entry["instructions"] == {
                "en": i["en"], "ru": i["ru"], "uz": i["uz-Latn"], "uz-Cyrl": i["uz-Cyrl"]
            }, eid


# -- migration v1143 --------------------------------------------------------------


@pytest.fixture
def connection():
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE exercise_library (exercise_id TEXT PRIMARY KEY, display_name JSON, instructions JSON)"
        )
        table = migration()._table()
        rows = []
        for eid, prev in PREVIOUS.items():
            n = prev["name"]
            rows.append({
                "exercise_id": eid,
                "display_name": {"en": n["en"], "ru": n["ru"], "uz": n["uz-Latn"], "uz-Latn": n["uz-Latn"], "uz-Cyrl": n["uz-Cyrl"]},
                "instructions": dict(prev["instructions"]),
            })
        rows += [
            {"exercise_id": "DOCTOR_ADDITION", "display_name": {"en": "Keep"}, "instructions": {"en": "Keep"}},
            {"exercise_id": "NULL_ROW", "display_name": None, "instructions": None},
        ]
        conn.execute(table.insert(), rows)
        yield conn
    engine.dispose()


def read(conn):
    table = migration()._table()
    return {
        r[0]: (r[1], r[2])
        for r in conn.execute(sa.select(table.c.exercise_id, table.c.display_name, table.c.instructions)).all()
    }


def bind(conn):
    module = migration()
    module.op = Operations(MigrationContext.configure(conn))
    return module


def as_rows(state):
    return [SimpleNamespace(exercise_id=e, display_name=d, instructions=i) for e, (d, i) in state.items()]


def test_upgrade_reaches_the_reviewed_text_is_idempotent_and_downgrade_restores(connection):
    module = bind(connection)
    before = read(connection)
    module.upgrade()
    module.upgrade()
    after = read(connection)
    for eid in REVIEWED:
        assert after[eid][0] == reviewed_display_name(eid), eid
        assert after[eid][1] == REVIEWED[eid]["instructions"], eid
    assert after["DOCTOR_ADDITION"] == before["DOCTOR_ADDITION"]
    assert after["NULL_ROW"] == before["NULL_ROW"]
    module.downgrade()
    assert read(connection) == before


def test_gate_fails_before_the_upgrade_and_passes_after_it(connection):
    module = bind(connection)
    assert inspect_reviewed_text(as_rows(read(connection)), REVIEWED)
    module.upgrade()
    assert inspect_reviewed_text(as_rows(read(connection)), REVIEWED) == []
    assert inspect_name_integrity(as_rows(read(connection)), set(REVIEWED)) == []


def test_an_edit_made_since_v1142_is_kept_in_both_directions(connection):
    module = bind(connection)
    table = module._table()
    eid = next(e for e in sorted(REVIEWED) if REVIEWED[e]["instructions"]["ru"] != PREVIOUS[e]["instructions"]["ru"])
    _names, instructions = read(connection)[eid]
    edited = {**instructions, "ru": "Clinician revision", "de": "Extra locale"}
    connection.execute(table.update().where(table.c.exercise_id == eid).values(instructions=edited))
    module.upgrade()
    row = read(connection)[eid][1]
    assert row["ru"] == "Clinician revision" and row["de"] == "Extra locale"
    assert row["uz-Latn"] == REVIEWED[eid]["instructions"]["uz-Latn"]
    module.downgrade()
    assert read(connection)[eid][1] == edited


@pytest.mark.parametrize("attribute", ["REVIEWED_SHA256", "PREVIOUS_SHA256"])
def test_a_tampered_catalogue_is_refused(monkeypatch, attribute):
    module = migration()
    monkeypatch.setattr(module, attribute, "0" * 64)
    with pytest.raises(ValueError, match="hash mismatch"):
        module._catalogues()


def test_migration_follows_v1142_on_the_single_unbranched_chain():
    # Was "is the single head"; later migrations (v1144 call_reason) legitimately
    # follow it. What must hold is one head and v1143 on its ancestry.
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    module = migration()
    assert module.down_revision == "v1142_repair_truncated_instructions"
    script = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    heads = script.get_heads()
    assert len(heads) == 1
    assert module.revision in {rev.revision for rev in script.iterate_revisions(heads[0], "base")}


# -- the deploy gate ---------------------------------------------------------------


def _row(eid):
    return SimpleNamespace(
        exercise_id=eid, display_name=reviewed_display_name(eid), instructions=dict(REVIEWED[eid]["instructions"])
    )


def test_gate_accepts_the_reviewed_text():
    rows = [_row(e) for e in REVIEWED]
    assert inspect_reviewed_text(rows, REVIEWED) == []
    assert inspect_name_integrity(rows, set(REVIEWED)) == []


@pytest.mark.parametrize("locale", ["ru", "uz-Latn", "uz-Cyrl"])
def test_gate_rejects_an_unreviewed_instruction_edit(locale):
    eid = sorted(REVIEWED)[0]
    row = _row(eid)
    row.instructions[locale] = row.instructions[locale] + " Extra."
    assert {"kind": "instruction_differs_from_reviewed_catalogue", "id": eid, "language": locale} in inspect_reviewed_text([row], REVIEWED)


@pytest.mark.parametrize("key", ["en", "ru", "uz", "uz-Latn", "uz-Cyrl"])
def test_gate_rejects_an_unreviewed_name_edit(key):
    eid = sorted(REVIEWED)[1]
    row = _row(eid)
    row.display_name[key] = "Changed"
    assert {"kind": "name_differs_from_reviewed_catalogue", "id": eid, "language": key} in inspect_reviewed_text([row], REVIEWED)


def test_gate_names_check_catches_diverged_uzbek_scripts():
    eid = sorted(REVIEWED)[2]
    row = _row(eid)
    row.display_name["uz-Cyrl"] = "Бутунлай бошқа ном"
    assert {"kind": "uzbek_scripts_diverge", "id": eid, "language": "uz-Cyrl"} in inspect_name_integrity([row], {eid})
