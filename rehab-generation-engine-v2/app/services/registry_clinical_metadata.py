"""The registry's clinical metadata as pinned repository data, and the step that puts it in a rebuilt database.

Ledger DD-3 / OM-65 / G-D7. Clinical metadata (phases, conditions, contraindications, precautions, default
dose, dose ranges, equipment, supervision) lived only in the database: the pinned identity catalogue
(data/registry-import/exercise_registry_v5_2461.csv) carries none, and the host seeder that wrote it from
app/services/registries/*.py inserts only missing ids. A rebuilt database is provisioned from the catalogue
first (host start.sh, provision_canonical_registry --bootstrap-empty), so the seeder then skipped every row
and the rebuilt registry held no clinical metadata at all.

data/registry-import/exercise_registry_clinical_metadata.csv is that metadata, derived from the repository's
registries exactly as the seeder maps them (scripts/build_registry_clinical_metadata.py) and pinned by hash.
`fill_missing` writes a field only where the stored value is NULL: a value a clinician edited, or one the
database already holds, is never overwritten, and re-running changes nothing. Identities no repository
registry defines are not in the file and are not given any metadata.

    python -m app.services.registry_clinical_metadata --apply   # after provisioning (host start.sh)
    python -m app.services.registry_clinical_metadata --check   # prints what --apply would write
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

import sqlalchemy as sa

METADATA_CSV = (
    Path(__file__).resolve().parents[2] / "data" / "registry-import" / "exercise_registry_clinical_metadata.csv"
)
# Re-pinned 2026-10-06 (audit P6): no seed entry states the null placeholder as contraindications
# (["None"]: 99 entries, key removed; ["None (<qualifier>)"]: 23 entries, key removed and the qualifier moved
# verbatim to precautions), so --apply never writes the placeholder back after v1186.
METADATA_SHA256 = "26aa2fa37f12b95178ad494d570cbd6e08c93361f399dbd203363a22cd318541"

# CSV column -> (exercise_library column, cell kind); the importer's own names and kinds.
COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("Aliases", "aliases", "json"),
    ("AllowedPhases", "allowed_phases", "json"),
    ("ApplicableConditions", "applicable_conditions", "json"),
    ("Contraindications", "contraindications", "json"),
    ("Precautions", "precautions", "json"),
    ("DefaultSets", "default_sets", "text"),
    ("DefaultReps", "default_reps", "text"),
    ("DefaultHold", "default_hold", "text"),
    ("DefaultFrequency", "default_frequency", "text"),
    ("ProgressionCriteria", "progression_criteria", "text"),
    ("EquipmentNeeded", "equipment_needed", "json"),
    ("SupervisionLevel", "supervision_level", "text"),
    ("DosageRanges", "dosage_ranges", "json"),
)


@lru_cache(maxsize=1)
def metadata_by_id() -> dict[str, dict[str, Any]]:
    """exercise_id -> {exercise_library column: value}, only the fields the source states."""
    raw = METADATA_CSV.read_bytes()
    if hashlib.sha256(raw).hexdigest() != METADATA_SHA256:
        raise ValueError("exercise_registry_clinical_metadata.csv hash mismatch")
    out: dict[str, dict[str, Any]] = {}
    for row in csv.DictReader(io.StringIO(raw.decode("utf-8"), newline="")):
        values: dict[str, Any] = {}
        for column, field, kind in COLUMNS:
            cell = (row.get(column) or "").strip()
            if cell:
                values[field] = json.loads(cell) if kind == "json" else cell
        out[row["ExerciseID"]] = values
    return out


def _table() -> sa.TableClause:
    return sa.table(
        "exercise_library",
        sa.column("exercise_id", sa.String()),
        *(sa.column(field, sa.JSON() if kind == "json" else sa.Text()) for _, field, kind in COLUMNS),
    )


def fill_missing(connection: Any, *, apply: bool = True) -> dict[str, int]:
    """Write each pinned field where the stored value is NULL; never overwrite. Returns counts."""
    table = _table()
    pinned = metadata_by_id()
    rows_filled = fields_filled = 0
    stored = connection.execute(sa.select(*table.c)).mappings().all()
    for row in stored:
        values = pinned.get(row["exercise_id"])
        if not values:
            continue
        missing = {field: value for field, value in values.items() if row[field] is None}
        if not missing:
            continue
        rows_filled += 1
        fields_filled += len(missing)
        if apply:
            connection.execute(
                table.update().where(table.c.exercise_id == row["exercise_id"]).values(**missing)
            )
    return {
        "rows_in_database": len(stored),
        "rows_with_pinned_metadata": len(pinned),
        "rows_filled": rows_filled,
        "fields_filled": fields_filled,
    }


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    from app.db.database import engine

    with engine.begin() as connection:
        result = fill_missing(connection, apply=args.apply)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
