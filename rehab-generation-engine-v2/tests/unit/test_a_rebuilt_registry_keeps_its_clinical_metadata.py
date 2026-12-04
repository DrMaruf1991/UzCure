"""DD-3 / OM-65 / G-D7: a rebuilt registry database keeps its clinical metadata.

Measured offline on 65b73a6 before this change:
  * the pinned identity catalogue data/registry-import/exercise_registry_v5_2461.csv has 16 identity /
    name / classification columns and no clinical metadata column;
  * app/services/registries/*.py define clinical metadata for 1,473 of its 2,461 identities;
  * the host rebuild path (start.sh: provision_canonical_registry --bootstrap-empty, then
    app.seeds.run_all) inserts every identity from the catalogue first, and the seeder that carries the
    registries' metadata inserts only missing ids (db_seeder.seed_exercises: `if existing: continue`):
    the rebuilt database holds clinical metadata for NO row.

Fixed: the metadata is pinned repository data (exercise_registry_clinical_metadata.csv, derived from the
registries exactly as the seeder maps them, hash-pinned), and `registry_clinical_metadata.fill_missing`
puts it into a rebuilt database (host start.sh step, host-integration/dd3-registry-clinical-metadata.patch).
Nothing is invented: the 988 identities no repository registry defines receive nothing.

Offline: an in-memory SQLite database, no network.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest
import sqlalchemy as sa

from app.services import registry_clinical_metadata as rcm

ROOT = Path(__file__).resolve().parents[2]
IDENTITY_CSV = ROOT / "data" / "registry-import" / "exercise_registry_v5_2461.csv"
FIELDS = [field for _, field, _ in rcm.COLUMNS]


def _identity_rows() -> list[dict[str, str]]:
    with IDENTITY_CSV.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _rebuilt_database() -> sa.engine.Engine:
    """An empty registry provisioned from the pinned catalogue, as the host bootstrap does."""
    engine = sa.create_engine("sqlite://")
    meta = sa.MetaData()
    table = sa.Table(
        "exercise_library",
        meta,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("exercise_id", sa.String, unique=True, nullable=False),
        sa.Column("canonical_name", sa.String, nullable=False),
        *(sa.Column(field, sa.JSON() if kind == "json" else sa.Text()) for _, field, kind in rcm.COLUMNS),
    )
    meta.create_all(engine)
    with engine.begin() as connection:
        connection.execute(
            table.insert(),
            [{"exercise_id": r["ExerciseID"], "canonical_name": r["CanonicalName"]} for r in _identity_rows()],
        )
    return engine


def _stored(engine) -> dict[str, dict]:
    with engine.connect() as connection:
        rows = connection.execute(sa.text("SELECT * FROM exercise_library")).mappings().all()
    decoded = {}
    for row in rows:
        values = {}
        for _, field, kind in rcm.COLUMNS:
            value = row[field]
            values[field] = json.loads(value) if (kind == "json" and value is not None) else value
        decoded[row["exercise_id"]] = values
    return decoded


def test_the_identity_catalogue_alone_carries_no_clinical_metadata():
    """The reproduction: what the host bootstrap reads has no metadata column at all."""
    header = set(_identity_rows()[0])
    assert not header & {column for column, _, _ in rcm.COLUMNS}, header


def test_the_pinned_metadata_is_the_database_registrys_own_data():
    """S9c (P2): the Python registries it was once derived from (scripts/build_registry_clinical_metadata,
    app/services/registries) are deleted; the pinned, hash-checked CSV is the registry's metadata."""
    pinned = rcm.metadata_by_id()
    identities = {row["ExerciseID"] for row in _identity_rows()}
    assert len(pinned) == 1473 and set(pinned) <= identities
    assert not list((ROOT / "app" / "services" / "registries").rglob("*.py"))
    assert not (ROOT / "scripts" / "build_registry_clinical_metadata.py").exists()


def test_a_rebuilt_database_gets_the_clinical_metadata_back():
    engine = _rebuilt_database()
    before = _stored(engine)
    assert len(before) == 2461
    assert all(value is None for row in before.values() for value in row.values()), "the defect: none after a rebuild"

    with engine.begin() as connection:
        result = rcm.fill_missing(connection)
    after = _stored(engine)
    pinned = rcm.metadata_by_id()
    assert result["rows_filled"] == len(pinned) == 1473
    for exercise_id, row in after.items():
        expected = pinned.get(exercise_id, {})
        assert {k: v for k, v in row.items() if v is not None} == expected, exercise_id
    with_contraindications = sum(1 for row in after.values() if row["contraindications"] is not None)
    # 122 seed entries recorded no contraindication (their placeholder ["None"] (99) or
    # ["None (<qualifier>)"] (23) was removed, v1186): they stay NULL, i.e. not recorded, after a rebuild.
    assert with_contraindications == 1473 - 99 - 23
    assert sum(1 for row in after.values() if all(v is None for v in row.values())) == 988


def test_a_stored_value_is_never_overwritten_and_a_rerun_changes_nothing():
    engine = _rebuilt_database()
    exercise_id = next(iter(rcm.metadata_by_id()))
    with engine.begin() as connection:
        connection.execute(
            sa.text("UPDATE exercise_library SET contraindications = :v WHERE exercise_id = :id"),
            {"v": json.dumps(["a clinician's edit"]), "id": exercise_id},
        )
        rcm.fill_missing(connection)
    assert _stored(engine)[exercise_id]["contraindications"] == ["a clinician's edit"]
    with engine.begin() as connection:
        again = rcm.fill_missing(connection)
    assert again["rows_filled"] == 0 and again["fields_filled"] == 0


def test_the_pinned_file_is_refused_when_it_changes(monkeypatch, tmp_path):
    changed = tmp_path / "metadata.csv"
    changed.write_bytes(rcm.METADATA_CSV.read_bytes() + b"\n")
    monkeypatch.setattr(rcm, "METADATA_CSV", changed)
    rcm.metadata_by_id.cache_clear()
    try:
        with pytest.raises(ValueError, match="hash mismatch"):
            rcm.metadata_by_id()
    finally:
        rcm.metadata_by_id.cache_clear()


def test_the_host_rebuild_path_runs_the_step_after_provisioning():
    patch = (ROOT / "host-integration" / "dd3-registry-clinical-metadata.patch").read_text(encoding="utf-8")
    assert "+++ b/app/scripts/bootstrap.py" in patch
    assert patch.index("provision_canonical_registry") < patch.index('+    ("app.services.registry_clinical_metadata", ("--apply",)),')
    from tests.host_patches import applied_host_patches

    assert "dd3-registry-clinical-metadata.patch" in applied_host_patches()
