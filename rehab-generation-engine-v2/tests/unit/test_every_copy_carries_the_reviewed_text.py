"""Every copy of the reviewed exercise text carries the catalogue's current wording (v1143 + v1156 + v1185).

app.core.exercise_text_catalogue is the reviewed text after every text migration. Its copies are the
registry CSV (names; provision_canonical_registry writes them into a rebuilt database, after the
migrations, so nothing corrects them later), the Python registries (the seeder and the cache fallback)
and the CSV pins in the integrity gate and the provisioner. Found 2026-10-06 in the backend assembled
from 8ae9713: those copies still held v1143's wording for the nine exercises v1156/v1185 correct, so a
rebuilt database got the uncorrected names of PD_BOXING_001 and PD_PWR_MOVES_001 and the gate refused
them (`name_differs_from_reviewed_catalogue`).
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.exercise_text_catalogue import reviewed_display_name, reviewed_exercise_text
from app.scripts.check_canonical_registry_integrity import (
    CATALOGUE_BASELINES,
    inspect_name_integrity,
    inspect_reviewed_text,
)

ROOT = Path(__file__).resolve().parents[2]
CSV_PATH = ROOT / "data/registry-import/exercise_registry_v5_2461.csv"
REVIEWED = reviewed_exercise_text()
COLUMNS = {"NameEN": "en", "NameRU": "ru", "NameUZ": "uz-Latn", "NameUZCyrl": "uz-Cyrl"}


def _csv_rows():
    return list(csv.DictReader(io.StringIO(CSV_PATH.read_bytes().decode("utf-8-sig"), newline="")))


def test_the_registry_csv_names_are_the_reviewed_names():
    differs = [
        (row["ExerciseID"], column)
        for row in _csv_rows()
        for column, locale in COLUMNS.items()
        if row[column] != REVIEWED[row["ExerciseID"]]["name"][locale]
    ]
    assert differs == []


def test_the_gate_and_the_provisioner_pin_the_csv_as_shipped():
    shipped = hashlib.sha256(CSV_PATH.read_bytes()).hexdigest()
    assert CATALOGUE_BASELINES["exercise_registry_v5_2461.csv"] == shipped
    provisioner = (ROOT / "app/scripts/provision_canonical_registry.py").read_text(encoding="utf-8")
    assert re.search(r'^CATALOGUE_SHA256 = "([0-9a-f]{64})"$', provisioner, re.M)[1] == shipped


def test_a_database_rebuilt_by_the_provisioner_passes_the_reviewed_text_gate():
    """start.sh: migrations, then provision_canonical_registry --bootstrap-empty (host importer)."""
    pytest.importorskip("app.scripts.import_exercise_registry_csv", reason="host importer: assembled backend only")
    from app.models.exercise_library import ExerciseLibrary
    from app.scripts.provision_canonical_registry import provision

    class MemorySession:
        rows: list = []

        def get_bind(self):
            return SimpleNamespace(dialect=SimpleNamespace(name="sqlite"))

        def query(self, model):
            assert model is ExerciseLibrary
            return SimpleNamespace(all=lambda: self.rows)

        def add(self, row):
            self.rows.append(row)

        def flush(self):
            pass

    db = MemorySession()
    db.rows = []
    assert provision(db, bootstrap_empty=True)["created"] == len(REVIEWED)
    assert inspect_reviewed_text(db.rows, REVIEWED) == []
    assert inspect_name_integrity(db.rows, set(REVIEWED)) == []
    assert all(row.display_name == reviewed_display_name(row.exercise_id) for row in db.rows)
