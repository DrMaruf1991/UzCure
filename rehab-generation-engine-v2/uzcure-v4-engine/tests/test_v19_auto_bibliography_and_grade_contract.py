"""Portable regression tests for the V19 PR87 automatic bibliography ledger
contract and scoped historical evidence grade consumer authority.

Uses self-contained synthetic fixtures (zero hardcoded workspace paths) so this
module can be dropped directly into uzcure-v4-engine/tests/.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest

from tools.registry_corrections.pr87_remediation import (
    PR87RemediationInputError,
    PinnedAutoBibliographyLedger,
    apply_auto_bibliography_to_row,
    canonical_full_row_sha256,
    load_verified_auto_bibliography_ledger,
    validate_auto_bibliography_coverage,
)
from uzcure_v4.prescription_authority import prescribing_row


def _sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _canon_sha256(obj) -> str:
    return _sha256(
        json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    )


def _sample_row_and_entry() -> tuple[dict, str, dict]:
    src1 = {"pmid": "31017023", "title": "Paper One", "journal": "Phys Ther", "year": 2019}
    src2 = {"pmid": "32196635", "title": "Paper Two", "journal": "Arch PMR", "year": 2020}
    row = {
        "exercise_id": "V1262_W15_001",
        "instructions": {"en": "Sit upright.", "ru": "Сядьте ровно."},
        "evidence_level": "A",
        "evidence_pmids": ["31017023", "32196635"],
        "evidence_source": "PubMed PMID:31017023 (Phys Ther 2019)",
        "evidence_provenance": {
            "evidence_level": "A",
            "pmids": ["31017023", "32196635"],
            "sources": [src1, src2],
        },
        "clinical_profile": {},
    }
    raw_line = json.dumps(row, ensure_ascii=False).encode("utf-8")
    raw_line_sha = _sha256(raw_line)
    entry = {
        "exercise_id": "V1262_W15_001",
        "assignment_mode": "condition",
        "producer_index": 0,
        "row_sha256": canonical_full_row_sha256(row),
        "instructions_sha256": _canon_sha256(row["instructions"]),
        "before_assignment_sha256": _canon_sha256(
            {
                "evidence_pmids": row["evidence_pmids"],
                "evidence_source": row["evidence_source"],
                "evidence_provenance": row["evidence_provenance"],
            }
        ),
        "raw_json_without_line_ending_sha256": raw_line_sha,
        "assignments": [
            {
                "pmid": "31017023",
                "bibliographic_record_sha256": _canon_sha256(src1),
                "direct_applicability": "unqualified_automatic_assignment",
            },
            {
                "pmid": "32196635",
                "bibliographic_record_sha256": _canon_sha256(src2),
                "direct_applicability": "unqualified_automatic_assignment",
            },
        ],
    }
    return row, raw_line_sha, entry


def _write_bundle(tmp_path: Path, entries: list[dict], manifest_doc: dict | None = None):
    raw_ledger = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries).encode("utf-8")
    lp = tmp_path / "ledger.jsonl"
    lp.write_bytes(raw_ledger)
    lsha = _sha256(raw_ledger)
    if manifest_doc is None:
        manifest_doc = {
            "schema_version": 1,
            "ledger_sha256": lsha,
            "rows": len(entries),
            "counts": {
                "assignments": sum(len(e.get("assignments") or []) for e in entries),
                "condition": sum(1 for e in entries if e.get("assignment_mode") == "condition"),
                "fallback": sum(1 for e in entries if e.get("assignment_mode") == "fallback"),
            },
        }
    raw_manifest = json.dumps(manifest_doc, ensure_ascii=False).encode("utf-8")
    mp = tmp_path / "manifest.json"
    mp.write_bytes(raw_manifest)
    return PinnedAutoBibliographyLedger(lp, lsha, mp, _sha256(raw_manifest))


def test_consumer_grade_authority_all_negative_and_positive_controls(tmp_path: Path):
    row, raw_line_sha, entry = _sample_row_and_entry()
    pins = _write_bundle(tmp_path, [entry])
    verified = load_verified_auto_bibliography_ledger(pins)
    out, stats = apply_auto_bibliography_to_row(row, row, verified, raw_line_sha256=raw_line_sha)
    assert stats["historical_grade_withheld"] is True

    # Stored catalogue provenance preserved verbatim
    assert out["evidence_level"] == "A"
    assert out["evidence_provenance"]["evidence_level"] == "A"
    assert out["evidence_provenance"]["sources"] == row["evidence_provenance"]["sources"]
    assert out["evidence_provenance"]["pmids"] == row["evidence_provenance"]["pmids"]

    # 1) Untouched automatic-origin row -> grade withheld
    proj = prescribing_row(out)
    assert proj["evidence_level"] is None
    assert proj["evidence_pmids"] == []
    assert proj["evidence_source"] is None

    # 2) Deleting historical_evidence_grade_disposition while automatic_bibliography_assignment_mode remains -> STILL withheld
    missing = copy.deepcopy(out)
    del missing["evidence_provenance"]["historical_evidence_grade_disposition"]
    assert prescribing_row(missing)["evidence_level"] is None

    # 3) Nulling historical_evidence_grade_disposition -> STILL withheld
    nulled = copy.deepcopy(out)
    nulled["evidence_provenance"]["historical_evidence_grade_disposition"] = None
    assert prescribing_row(nulled)["evidence_level"] is None

    # 4) Malformed historical_evidence_grade_disposition -> STILL withheld
    malformed = copy.deepcopy(out)
    malformed["evidence_provenance"]["historical_evidence_grade_disposition"] = []
    assert prescribing_row(malformed)["evidence_level"] is None

    # 5) Self-declared retained_with_qualified_claim + injected surviving PMID -> STILL withheld
    forged = copy.deepcopy(out)
    forged["evidence_pmids"] = ["999123"]
    forged["evidence_provenance"]["historical_evidence_grade_disposition"] = {
        "status": "retained_with_qualified_claim",
        "recorded_evidence_level": "A",
        "qualified_surviving_pmids": ["999123"],
    }
    assert prescribing_row(forged)["evidence_level"] is None

    # 6) Unrelated independent non-PMID guideline row with partial PMID exclusion -> grade B PRESERVED
    unrelated = {
        "exercise_id": "INDEP_001",
        "evidence_level": "B",
        "evidence_source": "Independent guideline, section 7",
        "evidence_pmids": ["123"],
        "evidence_provenance": {"withheld_direct_applicability_pmids": ["123"]},
        "clinical_profile": {},
    }
    u_proj = prescribing_row(unrelated)
    assert u_proj["evidence_level"] == "B"
    assert u_proj["evidence_source"] == "Independent guideline, section 7"
    assert u_proj["evidence_pmids"] == []

    # 7) Unmarked source-qualified row -> untouched
    unmarked = {
        "exercise_id": "QUAL_001",
        "evidence_level": "1A",
        "evidence_source": "PubMed PMID:88888888",
        "evidence_pmids": ["88888888"],
        "evidence_provenance": {"pmids": ["88888888"], "evidence_level": "1A"},
        "clinical_profile": {},
    }
    assert prescribing_row(unmarked) is unmarked


def test_fresh_baseline_manifest_schema_accepted(tmp_path: Path):
    row, raw_line_sha, entry = _sample_row_and_entry()
    raw_ledger = (json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8")
    lp = tmp_path / "fresh_ledger.jsonl"
    lp.write_bytes(raw_ledger)
    lsha = _sha256(raw_ledger)
    fresh_manifest = {
        "capture_hashes": {"fresh": "a" * 64},
        "fields_permitted_to_differ": ["aliases", "change_reason", "search_tsv", "version"],
        "ledgers": {
            "pr87-automatic-bibliography-ledger.jsonl": {
                "fresh_file_sha256": lsha,
                "records": 1,
            }
        },
    }
    mp = tmp_path / "fresh_manifest.json"
    raw_m = json.dumps(fresh_manifest).encode("utf-8")
    mp.write_bytes(raw_m)
    verified = load_verified_auto_bibliography_ledger(
        PinnedAutoBibliographyLedger(lp, lsha, mp, _sha256(raw_m))
    )
    out, _ = apply_auto_bibliography_to_row(row, row, verified, raw_line_sha256=raw_line_sha)
    assert prescribing_row(out)["evidence_level"] is None


@pytest.mark.parametrize(
    "case_name,mutator,manifest_mutator,coverage",
    [
        ("wrong_bibliographic_record_hash", lambda r: r["assignments"][0].update(bibliographic_record_sha256="0" * 64), None, None),
        ("wrong_valid_assignment_mode", lambda r: r.update(assignment_mode="fallback"), None, None),
        (
            "qualified_claim_receipt_rejected",
            lambda r: r["assignments"][0].update(
                direct_applicability="qualified_claim_receipt",
                qualified_claim_receipt={
                    "population": "p",
                    "intervention": "i",
                    "claim": "c",
                    "source_locator": "s",
                },
            ),
            None,
            None,
        ),
        ("wrong_row_sha256", lambda r: r.update(row_sha256="0" * 64), None, None),
        ("wrong_instructions_sha256", lambda r: r.update(instructions_sha256="0" * 64), None, None),
        ("wrong_before_assignment_sha256", lambda r: r.update(before_assignment_sha256="0" * 64), None, None),
        ("wrong_raw_line_sha256", lambda r: r.update(raw_json_without_line_ending_sha256="0" * 64), None, None),
        ("wrong_producer_index", lambda r: r.update(producer_index=1), None, None),
        ("bool_producer_index", lambda r: r.update(producer_index=False), None, None),
        ("duplicate_assignment", lambda r: r["assignments"].append(copy.deepcopy(r["assignments"][0])), None, None),
        ("wrong_pmid_membership", lambda r: r["assignments"][0].update(pmid="999999999"), None, None),
        ("unknown_applicability", lambda r: r["assignments"][0].update(direct_applicability="grant_all"), None, None),
        ("orphan_coverage", lambda r: None, None, []),
        ("missing_coverage", lambda r: None, None, ["V1262_W15_001", "EXTRA"]),
        ("wrong_manifest_binding", lambda r: None, lambda m: m.update(ledger_sha256="0" * 64), None),
        ("wrong_manifest_rows", lambda r: None, lambda m: m.update(rows=2), None),
        ("boolean_manifest_rows", lambda r: None, lambda m: m.update(rows=True), None),
        ("wrong_manifest_assignments", lambda r: None, lambda m: m.update(counts={"assignments": 99}), None),
        ("missing_manifest_assignments", lambda r: None, lambda m: m.update(counts={}), None),
    ],
)
def test_all_ledger_and_manifest_negative_controls_fail_closed(
    tmp_path: Path, case_name, mutator, manifest_mutator, coverage
):
    row, raw_line_sha, entry = _sample_row_and_entry()
    rec = copy.deepcopy(entry)
    mutator(rec)
    raw_ledger = (json.dumps(rec, ensure_ascii=False) + "\n").encode("utf-8")
    lp = tmp_path / f"{case_name}.jsonl"
    lp.write_bytes(raw_ledger)
    lsha = _sha256(raw_ledger)
    md = {
        "schema_version": 1,
        "ledger_sha256": lsha,
        "rows": 1,
        "counts": {"assignments": len(rec["assignments"]), "condition": 1, "fallback": 0},
    }
    if manifest_mutator:
        manifest_mutator(md)
    mp = tmp_path / f"{case_name}_manifest.json"
    raw_m = json.dumps(md).encode("utf-8")
    mp.write_bytes(raw_m)

    with pytest.raises(PR87RemediationInputError):
        verified = load_verified_auto_bibliography_ledger(
            PinnedAutoBibliographyLedger(lp, lsha, mp, _sha256(raw_m))
        )
        validate_auto_bibliography_coverage(verified, coverage if coverage is not None else [row["exercise_id"]])
        apply_auto_bibliography_to_row(row, row, verified, raw_line_sha256=raw_line_sha)


def test_duplicate_exercise_id_and_wrong_outer_pin_fail_closed(tmp_path: Path):
    _, _, entry = _sample_row_and_entry()
    dup = copy.deepcopy(entry)
    dup["producer_index"] = 1
    pins_dup = _write_bundle(tmp_path, [entry, dup])
    with pytest.raises(PR87RemediationInputError):
        load_verified_auto_bibliography_ledger(pins_dup)

    pins_ok = _write_bundle(tmp_path, [entry])
    bad_pin = PinnedAutoBibliographyLedger(
        pins_ok.ledger_path, "0" * 64, pins_ok.manifest_path, pins_ok.manifest_sha256
    )
    with pytest.raises(PR87RemediationInputError):
        load_verified_auto_bibliography_ledger(bad_pin)
