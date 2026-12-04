import csv
import hashlib
import io
from pathlib import Path
import shutil

import pytest

from tools.registry_corrections.pinned_lineage import (LineageInputError, METADATA_COLUMNS, V5_COLUMNS,
                            PinnedSource, load_lineage_tables)


@pytest.fixture
def directory(tmp_path):
    return tmp_path


def csv_source(path, headers, ids):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=sorted(headers))
    writer.writeheader()
    for eid in ids:
        writer.writerow({"ExerciseID": eid})
    raw = stream.getvalue().encode("utf-8-sig")
    path.write_bytes(raw)
    return PinnedSource(path, hashlib.sha256(raw).hexdigest())


def sources(directory):
    return {"clinical_metadata": csv_source(directory / "metadata.csv", METADATA_COLUMNS, ["A"]),
            "registry_v5": csv_source(directory / "v5.csv", V5_COLUMNS, ["A", "B"])}


def test_explicit_inputs_and_deep_immutability(directory):
    s = sources(directory)
    tables = load_lineage_tables(**s)
    assert set(tables.historical_by_id) == {"A"}
    assert tables.v5_only_ids == frozenset({"B"})
    assert [r.rows for r in tables.receipts] == [1, 2]
    with pytest.raises(TypeError): tables.historical_by_id["X"] = {}
    with pytest.raises(TypeError): tables.historical_by_id["A"]["DosageRanges"] = "{}"
    with pytest.raises(AttributeError): tables.v5_only_ids.add("X")
    s["clinical_metadata"].path.write_bytes(b"later source change")
    assert tables.historical_by_id["A"]["DosageRanges"] == ""


@pytest.mark.parametrize("role", ["clinical_metadata", "registry_v5"])
def test_missing_source_fails_without_any_output(directory, role):
    s = sources(directory);s[role].path.unlink()
    before = set(directory.iterdir())
    with pytest.raises(LineageInputError, match="regular source file"):
        load_lineage_tables(**s)
    assert set(directory.iterdir()) == before


@pytest.mark.parametrize("role", ["clinical_metadata", "registry_v5"])
def test_hash_mismatch_fails_before_parse(directory, role):
    s = sources(directory);s[role].path.write_bytes(b"invalid csv and changed bytes")
    with pytest.raises(LineageInputError, match="SHA-256 mismatch"):
        load_lineage_tables(**s)


def test_relocation_preserves_exact_result_and_receipts(directory):
    s = sources(directory);before = load_lineage_tables(**s)
    moved = directory / "different/nested/layout";moved.mkdir(parents=True)
    relocated = {}
    for key, spec in s.items():
        dest = moved / spec.path.name;shutil.copyfile(spec.path, dest)
        relocated[key] = PinnedSource(dest, spec.sha256)
    assert load_lineage_tables(**relocated) == before
    for spec in relocated.values(): spec.path.unlink()
    with pytest.raises(LineageInputError): load_lineage_tables(**relocated)


def test_no_ambient_cache_across_sources(directory):
    s = sources(directory);assert load_lineage_tables(**s).v5_only_ids == {"B"}
    s["registry_v5"] = csv_source(directory / "new.csv", V5_COLUMNS, ["A", "C"])
    assert load_lineage_tables(**s).v5_only_ids == {"C"}


@pytest.mark.parametrize("ids", [[], ["A", "A"], [" A"], [""]])
def test_empty_duplicate_or_ambiguous_identity_refused(directory, ids):
    s = sources(directory)
    s["clinical_metadata"] = csv_source(directory / "metadata.csv", METADATA_COLUMNS, ids)
    with pytest.raises(LineageInputError): load_lineage_tables(**s)


def test_identity_only_csv_cannot_silently_gain_quantitative_columns(directory):
    s = sources(directory)
    s["registry_v5"] = csv_source(directory / "v5.csv", V5_COLUMNS | {"DosageRanges"}, ["A", "B"])
    with pytest.raises(LineageInputError, match="unexpected CSV schema"):
        load_lineage_tables(**s)


@pytest.mark.parametrize("digest", ["", "0" * 63, "G" * 64, None])
def test_explicit_valid_hash_required(directory, digest):
    s = sources(directory);s["registry_v5"] = PinnedSource(s["registry_v5"].path, digest)
    with pytest.raises(LineageInputError, match="SHA-256 is required"):
        load_lineage_tables(**s)
