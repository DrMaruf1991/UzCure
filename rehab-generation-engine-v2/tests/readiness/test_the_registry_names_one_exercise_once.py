"""Exact registry IDs retain their own safety context, even when labels repeat.

Runtime provisions the current 2,461-row catalogue. Global name uniqueness and
same-name safety equality are false clinical invariants: contextual variants
have distinct identities. These source checks do not approve any registry row;
the repository still enforces eligibility and unresolved conflict withholding.
"""
from __future__ import annotations

import collections
import csv
import hashlib
from functools import lru_cache
from pathlib import Path

import pytest

from app.core.exercise_text_catalogue import reviewed_display_name, reviewed_exercise_text
from app.core.registry_identity import IdentityRow, identity_report, name_key, pinned_review_groups
from app.features.plan_generation.application.pipeline.sources import SourcesMixin
from app.features.plan_generation.infrastructure.exercise_repo import _row_to_registry
from app.models.exercise_library import ExerciseLibrary
from app.services.registry_clinical_metadata import metadata_by_id

REPO = Path(__file__).resolve().parents[2]
REGISTRY = REPO / "data" / "registry-import" / "exercise_registry_v5_2461.csv"
CATALOGUE_SHA256 = "f4d4d8e07cc40f09202f15e351299131832cf3f38457ba5859eea749ad507753"
LANGUAGES = ("en", "ru", "uz", "uz-cyrl")


@lru_cache(maxsize=1)
def _rows():
    with REGISTRY.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


@lru_cache(maxsize=1)
def _catalogue_candidates():
    """Pinned source through the actual DB-row/domain mapping, without a DB.

    Identity/scalars come from the CSV, reviewed names/instructions from the
    text catalogue, and clinical metadata is joined by ID as during bootstrap.
    Instantiating an ORM object here neither persists nor approves it.
    """
    text = reviewed_exercise_text()
    metadata = metadata_by_id()
    return tuple(
        _row_to_registry(ExerciseLibrary(
            exercise_id=row["ExerciseID"], canonical_name=row["CanonicalName"],
            display_name=reviewed_display_name(row["ExerciseID"]),
            instructions=text[row["ExerciseID"]]["instructions"],
            specialty=row["Specialty"], body_region=row["BodyRegion"], category=row["Category"],
            safety_level=row["SafetyLevel"] or None,
            evidence_level=row["EvidenceLevel"] or None, evidence_source=row["EvidenceSource"] or None,
            **metadata.get(row["ExerciseID"], {}),
        ))
        for row in _rows()
    )


def _identity():
    return identity_report(IdentityRow(row["ExerciseID"], row["CanonicalName"],
        row["Specialty"], row["SafetyLevel"] or None) for row in _rows())


def test_the_registry_is_the_current_pinned_catalogue():
    assert hashlib.sha256(REGISTRY.read_bytes()).hexdigest() == CATALOGUE_SHA256
    assert len(_rows()) == 2461
    assert {row["ExerciseID"] for row in _rows()} == set(reviewed_exercise_text())


def test_every_exercise_id_is_unique():
    ids = [row["ExerciseID"] for row in _rows()]
    assert all(ids)
    assert len(set(ids)) == len(ids)


def test_contextual_variants_remain_distinct_in_the_catalogue():
    groups = collections.defaultdict(list)
    for row in _rows():
        groups[name_key(row["NameEN"])].append(row)
    variants = [group for group in groups.values() if len(group) > 1]
    assert variants, "the regression needs actual repeated display names"
    assert any(len({row["SafetyLevel"] for row in group}) > 1 for group in variants)
    mapped = {row.exercise_id: row for row in _catalogue_candidates()}
    for group in variants:
        for source in group:
            candidate = mapped[source["ExerciseID"]]
            assert candidate.canonical_name == source["CanonicalName"]
            assert candidate.specialty == source["Specialty"]
            assert candidate.safety_level == (source["SafetyLevel"] or None)


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_source_identity_outside_conflict_review_keeps_its_safety_context(language):
    """The shared Author/Verify projection keeps each ID's own recorded value.

    Source membership is not approval. SQL adjacency separately exercises the
    runtime active/approved gate. Existing withheld IDs stay excluded here.
    """
    withheld = _identity().withheld_ids
    candidates = [row for row in _catalogue_candidates() if row.exercise_id not in withheld]
    projected = [SourcesMixin._candidate_row(row, language) for row in candidates]
    assert len({row["registry_id"] for row in projected}) == len(candidates)
    for candidate, row in zip(candidates, projected, strict=True):
        assert row["registry_id"] == candidate.exercise_id
        assert row["name"] == candidate.canonical_name
        assert row["specialty"] == candidate.specialty
        assert row.get("safety_level") == candidate.safety_level, candidate.exercise_id


def test_the_existing_source_conflicts_still_require_clinician_review():
    measured = {(group.name_key, group.specialty): frozenset(identifier for identifier, _ in group.members)
                for group in _identity().withheld}
    assert measured == pinned_review_groups()
    assert len(measured) == 6 and sum(map(len, measured.values())) == 12
