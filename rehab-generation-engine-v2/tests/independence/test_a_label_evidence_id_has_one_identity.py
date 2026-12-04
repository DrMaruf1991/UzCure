"""A regulatory label's evidence id is recognised and parsed in ONE place (R1g).

0569d8e said "four predicates identify a label -> one" and left three: the
advisor found `startswith("fdalabel:")` re-implemented at
claim_provenance_projection.py:110 and retrieval_permissions.py:285, :371
beside `drug_label_source.is_label_evidence_id`, and the id's structure parsed
again by its own regex in `evidence_identity`. An identity held by string
convention in four layers drifts one layer at a time (the identity-by-convention
class). Every reader asks drug_label_source.
"""

from __future__ import annotations

import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]
OWNER = ROOT / "app" / "features" / "plan_generation" / "infrastructure" / "drug_label_source.py"


def test_no_module_but_the_label_source_spells_the_label_prefix():
    offenders = []
    for path in (ROOT / "app").rglob("*.py"):
        if path == OWNER:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and "fdalabel:" in node.value:
                offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert offenders == [], "use drug_label_source.is_label_evidence_id / parse_label_evidence_id"


def test_the_one_parser_round_trips_the_id_the_label_source_builds():
    from app.features.plan_generation.infrastructure.drug_label_source import (
        LabelSection,
        is_label_evidence_id,
        parse_label_evidence_id,
    )

    section = LabelSection(set_id="abc-123", version="7", effective_time="", generic_name="warfarin",
                           section="warnings", text="")
    assert is_label_evidence_id(section.evidence_id)
    assert parse_label_evidence_id(section.evidence_id) == ("abc-123", "7", "warnings")
    assert parse_label_evidence_id("12345678") is None
    assert not is_label_evidence_id("12345678")
    assert parse_label_evidence_id("fdalabel:abc") is None  # a label prefix is not a label id


def test_evidence_identity_binds_a_label_by_the_one_parser():
    import pytest

    from app.features.plan_generation.infrastructure.retrieval_permissions import (
        EvidenceRecordExcluded,
        evidence_identity,
    )

    with pytest.raises(EvidenceRecordExcluded) as refused:
        evidence_identity({"pmid": "fdalabel:abc-123:v7:not_a_section", "passage": "x", "url": "u"})
    assert "label_section_unknown" in str(refused.value.permission_diagnostic)
    assert refused.value.pmid == "fdalabel:abc-123:v7:not_a_section"  # a well-formed label id is kept
