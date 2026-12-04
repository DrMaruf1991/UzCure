"""RG-8, OM-64: every registry canonical name follows the reviewed registry source.

The rows were seeded from app/services/registries/*.py, whose canonical names for 21 exercises
differed from the hash-pinned reviewed source (data/registry-import/exercise_registry_v5_2461.csv):
"→" arrows standing for a qualifier, and earlier lower-case forms. The .py data now carries the
reviewed names, and v1158 heals stored rows that still hold the seeded value.
"""
import csv
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CSV = ROOT / "data" / "registry-import" / "exercise_registry_v5_2461.csv"
PAIRS = ROOT / "alembic" / "data" / "registry_canonical_names_v1158_rg8.json"


def _reviewed() -> dict[str, str]:
    with CSV.open(encoding="utf-8-sig", newline="") as handle:
        return {row["ExerciseID"]: row["CanonicalName"] for row in csv.DictReader(handle)}


def _seed_names() -> dict[str, str]:
    found: dict[str, str] = {}
    for path in sorted((ROOT / "app" / "services" / "registries").glob("*.py")):
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r'"exercise_id":\s*"([^"]+)"(.{0,600}?)"canonical_name":\s*"([^"]*)"', text, re.S):
            found.setdefault(match.group(1), match.group(3))
        for match in re.finditer(r'"([A-Z0-9_]+)":\s*\{\s*"canonical_name":\s*"([^"]*)"', text):
            found.setdefault(match.group(1), match.group(2))
    return found


def test_every_seed_name_is_the_reviewed_name():
    reviewed = _reviewed()
    drift = {i: (name, reviewed[i]) for i, name in _seed_names().items() if i in reviewed and reviewed[i] != name}
    assert drift == {}


def test_no_seed_name_carries_an_arrow():
    assert [n for n in _seed_names().values() if "\u2192" in n] == []


def test_the_migration_pairs_end_on_the_reviewed_names():
    reviewed = _reviewed()
    pairs = json.loads(PAIRS.read_text(encoding="utf-8"))
    assert {i: pair[1] for i, pair in pairs.items()} == {i: reviewed[i] for i in pairs}
