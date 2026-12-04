"""v1186: the null placeholder in contraindications becomes NULL (not recorded) on exactly the listed rows.

Audit 2026-10-06 (P6). Staging (measured read-only, 2026-10-06) held `["None"]` on 100 rows and
`["None (<qualifier>)"]` on 21; the engine sent both to the author and the verifier as stated facts.
The seed registries define 99 of the first and 23 of the second shape; CR_EXT_MED_DIET_001 is the
100th, on staging and in no repository file. A qualified row's qualifier moves verbatim to precautions.
Real databases: SQLite always, and PostgreSQL (its own schema) when TEST_DATABASE_URL names a disposable
one. The migration file is loaded as alembic loads it; it imports no live app code (DD-9).
"""

from __future__ import annotations

import csv
import importlib.util
import json
import os
import uuid
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.services import registry_clinical_metadata as rcm
from tests._git_history import has_commit, missing_history, source_root

ROOT = Path(__file__).resolve().parents[2]
VERSIONS = ROOT / "alembic" / "versions"
NAME = "v1186_contraindications_none_placeholder_is_not_recorded"


def _load():
    spec = importlib.util.spec_from_file_location(NAME, VERSIONS / f"{NAME}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


LISTED = _load().listed()
IDS = LISTED["placeholder"]["exercise_ids"]
PLACEHOLDER = ["None"]
QUALIFIED = LISTED["qualified_placeholder"]

# Measured on staging 2026-10-06 (coordinator, read-only).
STAGING_ONLY_PLACEHOLDER = "CR_EXT_MED_DIET_001"
STAGING_QUALIFIED = {
    "ARTHR_TRANSFER_001": "None (adapt to precautions)",
    "CR_EXT_CHAIR_PROGRAM_001": "None (adapt intensity)",
    "RA_LOW_ROM_001": "None (adapt intensity)",
    **{
        eid: "None (adapt to ability)"
        for eid in (
            "CR_EXT_MAINTENANCE_001", "FRAIL_SAFE_TRANSFER_001", "NEURO_MOTOR_RELEARN_001",
            "NEURO_POSTURAL_SET_001", "STROKE_COMMUNITY_REINT_001", "STROKE_FALL_PREV_001",
            "STROKE_GOAL_ORIENT_001", "STROKE_GROOM_001", "STROKE_MONEY_001", "STROKE_PHONE_001",
            "STROKE_PROBLEM_ADL_001", "STROKE_PROG_LOAD_001", "STROKE_TOILET_ADL_001",
        )
    },
    **{
        eid: "None (adapt to severity)"
        for eid in (
            "STROKE_APHASIA_001", "STROKE_CONVERSE_001", "STROKE_NAMING_001",
            "STROKE_READING_001", "STROKE_WRITING_REHAB_001",
        )
    },
}
BASE_CSV_COMMIT = "a791cc5"


@pytest.fixture(params=["sqlite", "postgres"])
def engine(request):
    if request.param == "postgres":
        url = os.environ.get("TEST_DATABASE_URL", "")
        if not url.startswith("postgresql"):
            pytest.skip("disposable PostgreSQL URL required")
        from tests.conftest import assert_safe_destructive_target

        admin = sa.create_engine(url)
        assert_safe_destructive_target(admin)
        schema = "v1186_" + uuid.uuid4().hex
        with admin.begin() as db:
            db.execute(sa.text(f"CREATE SCHEMA {schema}"))
        engine = sa.create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    else:
        admin, schema = None, None
        engine = sa.create_engine("sqlite://")
    meta = sa.MetaData()
    sa.Table(
        "exercise_library",
        meta,
        sa.Column("exercise_id", sa.String, primary_key=True),
        *(sa.Column(field, sa.JSON() if kind == "json" else sa.Text()) for _, field, kind in rcm.COLUMNS),
    )
    meta.create_all(engine)
    try:
        yield engine
    finally:
        engine.dispose()
        if admin is not None:
            with admin.begin() as db:
                db.execute(sa.text(f"DROP SCHEMA {schema} CASCADE"))
            admin.dispose()


def _run(conn, fn):
    migration = _load()
    migration.op = Operations(MigrationContext.configure(conn))
    getattr(migration, fn)()


def _insert(conn, rows: dict[str, tuple[object, object]]) -> None:
    table = sa.table(
        "exercise_library",
        sa.column("exercise_id"),
        sa.column("contraindications", sa.JSON()),
        sa.column("precautions", sa.JSON()),
    )
    for exercise_id, (contraindications, precautions) in rows.items():
        conn.execute(
            table.insert().values(
                exercise_id=exercise_id,
                contraindications=sa.null() if contraindications is None else contraindications,
                precautions=sa.null() if precautions is None else precautions,
            )
        )


def _fields(conn) -> dict[str, tuple[object, object]]:
    def load(value):
        return json.loads(value) if isinstance(value, str) else value

    return {
        exercise_id: (load(c), load(p))
        for exercise_id, c, p in conn.execute(
            sa.text("SELECT exercise_id, contraindications, precautions FROM exercise_library")
        )
    }


def test_the_listed_ids_are_exactly_the_placeholder_rows_of_the_seeds_and_of_staging():
    import subprocess

    identities = {
        row["ExerciseID"]
        for row in csv.DictReader(
            (ROOT / "data" / "registry-import" / "exercise_registry_v5_2461.csv").open(encoding="utf-8-sig", newline="")
        )
    }
    assert LISTED["field"] == "contraindications" and LISTED["placeholder"]["contraindications"] == PLACEHOLDER
    assert len(IDS) == len(set(IDS)) == 100 and IDS == sorted(IDS)
    assert set(IDS) <= identities and set(QUALIFIED) <= identities
    assert not set(IDS) & set(QUALIFIED)
    # Every staging measurement is listed, with the placeholder it holds there.
    assert STAGING_ONLY_PLACEHOLDER in IDS
    assert {eid: QUALIFIED[eid]["contraindications"] for eid in STAGING_QUALIFIED} == {
        eid: [text] for eid, text in STAGING_QUALIFIED.items()
    }
    # Each qualifier is the placeholder's parenthetical, verbatim.
    for eid, spec in QUALIFIED.items():
        assert spec["contraindications"] == [f"None ({spec['precaution']})"], eid
    # The rest are exactly the seed entries that shipped a placeholder (the CSV before this branch).
    # That CSV is read from this repository's history, which only a checkout of the engine has: the
    # tree host-integration/assemble.sh builds is a `git archive` export with no history (measured
    # 2026-10-06: `git show` exit 128 there). The engine checkout runs the provenance half.
    if not has_commit(ROOT, BASE_CSV_COMMIT):
        pytest.skip(f"no history of {BASE_CSV_COMMIT} here: {missing_history(ROOT) or 'commit absent'}")
    shipped = subprocess.run(
        ["git", "show", f"{BASE_CSV_COMMIT}:data/registry-import/exercise_registry_clinical_metadata.csv"],
        cwd=source_root(ROOT), capture_output=True, check=True,
    ).stdout.decode("utf-8")
    before = {row["ExerciseID"]: row for row in csv.DictReader(shipped.splitlines())}
    assert {eid for eid, r in before.items() if r["Contraindications"] == '["None"]'} == set(IDS) - {STAGING_ONLY_PLACEHOLDER}
    assert STAGING_ONLY_PLACEHOLDER not in before
    assert {
        eid for eid, r in before.items()
        if r["Contraindications"].startswith('["None (') and len(json.loads(r["Contraindications"])) == 1
    } == set(QUALIFIED)
    # The re-pinned metadata no longer states the field for them and carries each qualifier in precautions.
    pinned = rcm.metadata_by_id()
    assert {eid for eid, values in pinned.items() if "contraindications" not in values} == (
        set(IDS) - {STAGING_ONLY_PLACEHOLDER}
    ) | set(QUALIFIED)
    for eid, spec in QUALIFIED.items():
        assert pinned[eid]["precautions"] == [*json.loads(before[eid]["Precautions"]), spec["precaution"]], eid


def test_upgrade_clears_only_the_placeholder_keeps_edits_is_idempotent_and_downgrade_restores(engine):
    edited, recorded_none = IDS[0], IDS[1]
    unlisted = "NOT_LISTED_001"
    shipped = {
        **{exercise_id: (PLACEHOLDER, ["p"]) for exercise_id in IDS},
        edited: (["a clinician's edit"], ["p"]),
        recorded_none: ([], None),
        unlisted: (PLACEHOLDER, None),
    }
    with engine.begin() as conn:
        _insert(conn, shipped)
        _run(conn, "upgrade")
        after = _fields(conn)
        cleared = [eid for eid in IDS if shipped[eid][0] == PLACEHOLDER]
        assert len(cleared) == 98 and STAGING_ONLY_PLACEHOLDER in cleared
        assert all(after[eid] == (None, ["p"]) for eid in cleared), "not recorded: NULL; precautions untouched"
        assert after[edited] == shipped[edited], "an edit made since is kept"
        assert after[recorded_none] == shipped[recorded_none], "only the placeholder is changed"
        assert after[unlisted] == shipped[unlisted], "only the listed ids are changed"
        _run(conn, "upgrade")
        assert _fields(conn) == after, "idempotent"
        _run(conn, "downgrade")
        assert _fields(conn) == shipped


def test_a_qualified_placeholder_moves_its_qualifier_to_precautions_and_back_exactly(engine):
    ids = sorted(QUALIFIED)
    moved, empty, already, null_precautions, edited = ids[0], ids[1], ids[2], ids[3], ids[4]
    q = {eid: QUALIFIED[eid]["precaution"] for eid in ids}
    shipped = {
        **{eid: (QUALIFIED[eid]["contraindications"], ["Recorded precaution"]) for eid in ids},
        empty: (QUALIFIED[empty]["contraindications"], []),
        already: (QUALIFIED[already]["contraindications"], [q[already], "Recorded precaution"]),
        null_precautions: (QUALIFIED[null_precautions]["contraindications"], None),
        edited: (["a clinician's edit"], ["Recorded precaution"]),
        "NOT_LISTED_002": (["None (adapt to ability)"], ["x"]),
    }
    with engine.begin() as conn:
        _insert(conn, shipped)
        _run(conn, "upgrade")
        after = _fields(conn)
        assert after[moved] == (None, ["Recorded precaution", q[moved]]), "qualifier appended verbatim"
        assert after[empty] == (None, [q[empty]])
        changed = [eid for eid in ids if after[eid] != shipped[eid]]
        assert len(changed) == len(ids) - 3
        # Left as they are: the qualifier already present, NULL precautions (no exact inverse), an edit.
        for eid in (already, null_precautions, edited):
            assert after[eid] == shipped[eid], eid
        assert after["NOT_LISTED_002"] == shipped["NOT_LISTED_002"]
        _run(conn, "upgrade")
        assert _fields(conn) == after, "idempotent"
        _run(conn, "downgrade")
        assert _fields(conn) == shipped, "downgrade restores both fields exactly"
        _run(conn, "upgrade")
        # A precaution a clinician added after the upgrade is kept by the downgrade (and the row with it).
        table = sa.table("exercise_library", sa.column("exercise_id"), sa.column("precautions", sa.JSON()))
        conn.execute(table.update().where(table.c.exercise_id == moved).values(
            precautions=["Recorded precaution", q[moved], "added since"]))
        _run(conn, "downgrade")
        assert _fields(conn)[moved] == (None, ["Recorded precaution", q[moved], "added since"])


def test_the_rebuild_step_never_writes_the_placeholder_back(engine):
    """host start.sh runs `registry_clinical_metadata --apply` after the migrations on every boot."""
    pinned = rcm.metadata_by_id()
    with engine.begin() as conn:
        _insert(conn, {
            **{eid: (PLACEHOLDER, None) for eid in IDS},
            **{eid: (spec["contraindications"], None) for eid, spec in QUALIFIED.items()},
        })
        _run(conn, "upgrade")
        rcm.fill_missing(conn)
        stored = _fields(conn)
        assert all(stored[eid][0] is None for eid in IDS)
        # A qualified row with NULL precautions is left by v1186 (no exact inverse); the rebuild step
        # then fills its precautions from the re-pinned data, which carries the qualifier.
        for eid, spec in QUALIFIED.items():
            assert stored[eid][0] == spec["contraindications"]
            assert spec["precaution"] in stored[eid][1] == pinned[eid]["precautions"]


def test_a_changed_list_is_refused(monkeypatch):
    migration = _load()
    original = Path(migration.__file__).parent.parent / "data" / "registry_contraindications_v1186_none_placeholder.json"
    raw = original.read_bytes()
    assert raw.endswith(b"\n") and b"\r\n" not in raw
    monkeypatch.setattr(migration, "LISTED_SHA256", "0" * 64)
    with pytest.raises(ValueError, match="hash mismatch"):
        migration.listed()


def test_no_registry_metadata_entry_states_the_null_placeholder_as_a_safety_value():
    """Guard: the class cannot come back through the registry's pinned metadata, in either shape.
    (S9c: the Python seed registries this read are deleted; the database registry is provisioned
    from the pinned metadata alone.)"""
    from app.features.plan_generation.domain.registry_recording import is_placeholder
    from app.services.registry_clinical_metadata import metadata_by_id

    offenders = [
        (exercise_id, field, item)
        for exercise_id, entry in metadata_by_id().items()
        for field in ("contraindications", "precautions")
        if isinstance(entry.get(field), list)
        for item in entry[field]
        if item is None or not str(item).strip() or is_placeholder(item)
    ]
    assert offenders == []
