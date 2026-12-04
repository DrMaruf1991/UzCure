"""RC-031 hermetic half: the identity report, the doctor's findings, the pinned
review list and the retired name resolver.

The Postgres half (every generation read withholds; every ORM write is
guarded) is tests/integration/test_registry_name_conflicts_pg.py.
"""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CSV = ROOT / "data" / "registry-import" / "exercise_registry_v5_2461.csv"


def _rows(*triples):
    from app.core.registry_identity import IdentityRow

    return [IdentityRow(exercise_id=i, canonical_name=n, specialty=s, safety_level=l) for i, n, s, l in triples]


def test_a_same_specialty_conflict_is_withheld_and_a_cross_specialty_variant_is_not():
    from app.core.registry_identity import identity_report

    report = identity_report(_rows(
        ("A1", "Dead Bug Exercise", "msk", "low"),
        ("A2", "dead bug  exercise", "msk", "very_low"),
        ("B1", "Dead Bug Exercise", "neuro", "moderate"),
        ("C1", "Sit to Stand", "msk", "low"),
        ("C2", "Sit to Stand", "msk", "low"),
    ))
    assert report.withheld_ids == frozenset({"A1", "A2"})
    assert [g.specialty for g in report.withheld] == ["msk"]
    # Same name, same level, same specialty: a duplicate, not a safety conflict.
    assert "C1" not in report.withheld_ids and "C2" not in report.withheld_ids
    assert [v["exercise_id"] for v in report.variants_of("B1")] == ["A1", "A2"]
    assert report.variants_of("C1") == []


def test_an_unknown_level_is_a_conflict_not_a_match():
    from app.core.registry_identity import identity_report

    report = identity_report(_rows(("X1", "Bird Dog", "msk", "low"), ("X2", "Bird Dog", "msk", None)))
    assert report.withheld_ids == frozenset({"X1", "X2"})


def test_the_pinned_review_list_is_exactly_the_reviewed_sources_conflicts():
    """The list may only shrink: it is the registry source's own conflict set,
    measured LIVE on preview and staging 2026-10-09 (6 groups, 12 rows)."""
    from app.core.registry_identity import identity_report, pinned_review_groups

    with CSV.open(encoding="utf-8-sig") as fh:
        source = list(csv.DictReader(fh))
    report = identity_report(_rows(*(
        (r["ExerciseID"], r["CanonicalName"], r["Specialty"], r["SafetyLevel"] or None) for r in source
    )))
    measured = {(g.name_key, g.specialty): frozenset(m[0] for m in g.members) for g in report.withheld}
    assert pinned_review_groups() == measured
    assert len(measured) == 6 and sum(len(v) for v in measured.values()) == 12


def test_write_refusal_allows_only_pinned_groups_without_new_members():
    from app.core.registry_identity import identity_report, refused_groups

    pinned = {("dead bug exercise", "msk"): frozenset({"A1", "A2"})}
    base = [("A1", "Dead Bug Exercise", "msk", "low"), ("A2", "Dead Bug Exercise", "msk", "very_low")]
    touched = {("dead bug exercise", "msk")}
    assert refused_groups(identity_report(_rows(*base)), touched, pinned) == []
    joined = identity_report(_rows(*base, ("A3", "Dead Bug Exercise", "msk", "high")))
    assert [g.name_key for g in refused_groups(joined, touched, pinned)] == ["dead bug exercise"]
    fresh = identity_report(_rows(("P1", "Pelvic Tilt", "msk", "low"), ("P2", "pelvic tilt", "msk", "high")))
    assert refused_groups(fresh, {("pelvic tilt", "msk")}, pinned)
    # A conflict elsewhere in the registry is not this write's to refuse.
    assert refused_groups(fresh, {("sit to stand", "msk")}, pinned) == []


def test_the_doctor_is_told_in_four_languages():
    from app.features.plan_generation.application.pipeline.registry_orchestration import (
        REGISTRY_IDENTITY_CONFLICT_WITHHELD,
        REGISTRY_NAME_VARIANT_SAFETY_DIFFERS,
        retrieval_identity_findings,
    )
    from app.features.plan_generation.application.review_localization import finding_detail

    audit = {"registry_identity": {
        "withheld_conflict_groups": [{"name_key": "dead bug exercise", "specialty": "msk", "members": [
            {"exercise_id": "A1", "safety_level": "low"}, {"exercise_id": "A2", "safety_level": "very_low"}]}],
        "needs_naming_withheld_group": [{"need_index": 0, "exercise_ids": ["A1", "A2"]}],
        "offered_with_other_population_variants": [{
            "exercise_id": "B1", "specialty": "neuro", "safety_level": "moderate",
            "variants": [{"exercise_id": "A1", "specialty": "msk", "safety_level": "low", "withheld": True}]}],
    }}
    findings = retrieval_identity_findings(audit)
    assert [f["kind"] for f in findings] == [REGISTRY_IDENTITY_CONFLICT_WITHHELD, REGISTRY_NAME_VARIANT_SAFETY_DIFFERS]
    assert findings[0]["paths"] == ["A1", "A2"] and findings[1]["paths"] == ["B1"]
    # Without the audit's names a subject falls back to the identifier, never to nothing.
    assert findings[1]["subjects"] == {"B1": {"text": "B1", "source": "registry"}}
    for finding in findings:
        texts = {lang: finding_detail(finding, lang) for lang in ("en", "ru", "uz", "uz-cyrl")}
        assert all(texts.values()) and len(set(texts.values())) == 4, texts
    # Nothing to say, nothing said.
    assert retrieval_identity_findings({"registry_identity": {
        "withheld_conflict_groups": [{"name_key": "x", "specialty": "msk", "members": []}],
        "needs_naming_withheld_group": [], "offered_with_other_population_variants": []}}) == []
    assert retrieval_identity_findings({}) == []
