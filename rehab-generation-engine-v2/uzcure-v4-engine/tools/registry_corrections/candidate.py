"""Frozen V13 clinical reconciliation, with explicit input/invariant validation.
Release counts are supplied separately; this module performs no I/O.
"""
from __future__ import annotations
import copy
import hashlib
import json
from collections import Counter
from typing import Any
from .clinical_semantics import reconcile_row_v13, verified_video_fingerprint

from .source_revision_ledger import AUTHORIZED_RETIREMENT_STATUS
from .remediation_scope import classify_row_scope, ScopeInputError
from .pr87_remediation import (
    apply_auto_bibliography_to_row,
    apply_pr87_ledgers_to_row,
    validate_auto_bibliography_coverage,
    validate_pr87_coverage,
)

class CandidateError(ValueError):
    """Input or preservation gate failed; no candidate may be published."""

SOURCE_PROVENANCE = {'version': 'V13', 'semantic_invariants.py': 'fd8d58395a783e03513b6a6d1abb4cfa5f3c6b3b074979f4d024ef8ae7a5260f', 'source_revision_ledger.py': 'f2eee81eacd4a1e662f79c680b26e293731b9cefbc15e874bd2eef969bdbc53f', 'remediation_scope.py': 'a2295090a49ec533e1a23501111705c855b462a84a9b2687fbff1ca1308884c9', 'legacy_factory': 'unchanged packaged constants and pure functions; no ambient generator import'}

PROTECTED_WORKFLOW_AND_MEDIA_COLUMNS: tuple[str, ...] = (
    "approval_status",
    "is_active",
    "governance_tier",
    "next_exercise_id",
    "prerequisite_exercise_id",
    "video_url",
    "thumbnail_url",
    "video_status",
    "video_content_sha256",
    "video_content_review",
    "video_managed_object_id",
)

CANONICAL_CLINICAL_COLUMNS: tuple[str, ...] = (
    "exercise_id", "is_active", "approval_status", "governance_tier", "canonical_name",
    "display_name", "instructions", "applicable_conditions", "aliases", "contraindications",
    "precautions", "progression_criteria", "default_sets", "default_reps", "default_hold",
    "default_frequency", "dosage_ranges", "equipment_needed", "icf_codes", "evidence_pmids",
    "video_status", "video_url", "video_content_sha256", "video_managed_object_id",
    "next_exercise_id", "prerequisite_exercise_id", "clinical_profile", "evidence_provenance",
)


def canonical_clinical_sha256(row: dict[str, Any]) -> str:
    payload = {c: row.get(c) for c in CANONICAL_CLINICAL_COLUMNS}
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _norm_set(items: list[Any] | None) -> set[str]:
    return {str(x).strip().lower() for x in (items or []) if str(x).strip()}


def reconcile_candidate(
    raw_rows,
    astra,
    lineage_bundle,
    revision_ledger,
    remediation_scope,
    pr87_ledgers=None,
    auto_bib_ledger=None,
    raw_line_sha256_by_id=None,
):
    if not isinstance(astra, dict) or not isinstance(raw_rows, list) or not raw_rows:
        raise CandidateError("Nonempty registry list and audit object required")
    seen = set()
    for row in raw_rows:
        eid = row.get("exercise_id") if isinstance(row, dict) else None
        if not isinstance(eid, str) or not eid or eid != eid.strip() or eid in seen:
            raise CandidateError("Missing, invalid or duplicate registry exercise identity")
        seen.add(eid)
    narrative_borg_ids: set[str] = set()
    hold_conflict_ids: set[str] = set()
    for rec in astra.get("clinical_defects") or []:
        eid = rec["exercise_id"]
        for fn in rec.get("findings") or []:
            if fn.get("rule") == "instruction_RPE_exceeds_structured_cap":
                narrative_borg_ids.add(eid)
            elif fn.get("rule") == "instruction_default_hold_conflict":
                hold_conflict_ids.add(eid)

    pmid_corrections: dict[str, list[dict[str, Any]]] = {}
    for item in (astra.get("evidence_audit") or {}).get("all_515_pmid_results") or []:
        links = item.get("correction_links") or []
        if links:
            pmid_corrections[str(item["pmid"])] = links

    before_by_id = {r["exercise_id"]: r for r in raw_rows}
    before_hashes = {eid: canonical_clinical_sha256(r) for eid, r in before_by_id.items()}
    before_verified_fps = {
        eid: verified_video_fingerprint(r)
        for eid, r in before_by_id.items()
        if r.get("is_active") and r.get("video_status") == "verified"
    }


    authorized_ledger_ids = frozenset(
        eid
        for eid, entry in revision_ledger.entries_by_id.items()
        if entry.status == AUTHORIZED_RETIREMENT_STATUS
    )

    # Phase 1: Explicit scope-bound reconciliation (V13 fail-closed on any ledger or scope drift)
    after_by_id: dict[str, dict[str, Any]] = {}
    remediated_ids: list[str] = []
    passthrough_ids: list[str] = []
    pr87_counts = Counter()
    auto_bib_counts = Counter()

    for r in raw_rows:
        eid = r["exercise_id"]
        disposition = classify_row_scope(
            r,
            remediation_scope,
            canonical_clinical_sha256,
            defer_before_hash_check_ids=authorized_ledger_ids,
        )
        if disposition == "remediate":
            # Run V13 reconciliation first so any ledger 4-locale or old-guard drift raises SourceRevisionInputError
            after_by_id[eid] = reconcile_row_v13(
                r,
                is_verified_video=(eid in before_verified_fps),
                narrative_borg_conflict_ids=frozenset(narrative_borg_ids),
                hold_conflict_ids=frozenset(hold_conflict_ids),
                pmid_corrections=pmid_corrections,
                lineage_bundle=lineage_bundle,
                source_revision_ledger=revision_ledger,
            )
            # Now enforce pinned before-row hash for deferred ledger IDs too
            expected_before_sha = remediation_scope.eligible_before_sha256_by_id[eid]
            if before_hashes[eid] != expected_before_sha:
                raise ScopeInputError(
                    f"Pinned before-row hash drift on {eid}: expected {expected_before_sha}, got {before_hashes[eid]}"
                )
            remediated_ids.append(eid)
        else:
            if pr87_ledgers is None:
                after_by_id[eid] = copy.deepcopy(r)
            else:
                after_by_id[eid], stats = apply_pr87_ledgers_to_row(r, pr87_ledgers)
                pr87_counts[stats['disposition']] += 1
                for name in ('rest_restored', 'time_dropped', 'hold_alias_removed',
                             'hold_numeric_withheld', 'hold_whole_row_held', 'rpe_withheld'):
                    if stats.get(name):
                        pr87_counts[name] += 1
                if stats.get('evidence_withheld_count'):
                    pr87_counts['evidence_rows_withheld'] += 1
                    pr87_counts['evidence_assignments_withheld'] += stats['evidence_withheld_count']
            if auto_bib_ledger is not None:
                raw_line_sha = (
                    raw_line_sha256_by_id.get(eid)
                    if isinstance(raw_line_sha256_by_id, dict)
                    else None
                )
                after_by_id[eid], ab_stats = apply_auto_bibliography_to_row(
                    r, after_by_id[eid], auto_bib_ledger, raw_line_sha256=raw_line_sha
                )
                auto_bib_counts['rows_processed'] += 1
                auto_bib_counts[f"mode_{ab_stats['assignment_mode']}"] += 1
                auto_bib_counts['unqualified_assignments_withheld'] += ab_stats['unqualified_assignments']
                if ab_stats.get('historical_grade_withheld'):
                    auto_bib_counts['historical_grades_withheld'] += 1
            passthrough_ids.append(eid)

    if pr87_ledgers is not None:
        validate_pr87_coverage(pr87_ledgers, passthrough_ids)
    if auto_bib_ledger is not None:
        validate_auto_bibliography_coverage(auto_bib_ledger, passthrough_ids)

    # Phase 2: Strict Clinical-Equivalence Duplicate Gate
    adjudicated_dups = astra.get("adjudicated_duplicates") or []
    retire_to_keep: dict[str, str] = {}
    dup_decisions: list[dict[str, Any]] = []

    for dup in adjudicated_dups:
        keep_id = dup["keep_id"]
        retire_id = dup["retire_id"]
        if keep_id not in remediated_ids or retire_id not in remediated_ids:
            raise CandidateError("Duplicate adjudication outside authorized remediation scope")
        k_r = before_by_id[keep_id]
        t_r = before_by_id[retire_id]

        diffs = []
        if retire_id in before_verified_fps:
            diffs.append("retiree_has_verified_video")
        if k_r.get("specialty") != t_r.get("specialty"):
            diffs.append(f"specialty:{k_r.get('specialty')}!={t_r.get('specialty')}")
        if _norm_set(k_r.get("allowed_phases")) != _norm_set(t_r.get("allowed_phases")):
            diffs.append("allowed_phases_differ")
        if _norm_set(t_r.get("applicable_conditions")) - _norm_set(k_r.get("applicable_conditions")):
            diffs.append("retiree_has_extra_conditions")
        if _norm_set(t_r.get("contraindications")) - _norm_set(k_r.get("contraindications")):
            diffs.append("retiree_has_extra_contraindications")
        if _norm_set(t_r.get("precautions")) - _norm_set(k_r.get("precautions")):
            diffs.append("retiree_has_extra_precautions")
        if _norm_set(k_r.get("equipment_needed")) != _norm_set(t_r.get("equipment_needed")):
            diffs.append("equipment_needed_differs")
        if str(k_r.get("supervision_level") or "").lower() != str(t_r.get("supervision_level") or "").lower():
            diffs.append("supervision_level_differs")
        for dfld in ("default_sets", "default_reps", "default_hold", "default_frequency"):
            if str(k_r.get(dfld) or "").strip().lower() != str(t_r.get(dfld) or "").strip().lower():
                diffs.append(f"{dfld}_differs")
        k_rest = (k_r.get("dosage_ranges") or {}).get("rest_seconds")
        t_rest = (t_r.get("dosage_ranges") or {}).get("rest_seconds")
        if k_rest != t_rest:
            diffs.append(f"rest_seconds:{k_rest}!={t_rest}")

        decision = "RETIRED_STRICT_CLINICAL_EQUIVALENCE" if not diffs else "RETAINED_ACTIVE_CONTEXT_OR_DOSE_DIFFERS"
        if not diffs:
            retire_to_keep[retire_id] = keep_id
            after_by_id[retire_id]["is_active"] = False

        dup_decisions.append({
            "keep_id": keep_id,
            "retire_id": retire_id,
            "decision": decision,
            "clinical_differences": diffs,
        })

    after_rows = [after_by_id[r["exercise_id"]] for r in raw_rows]
    active_after = [r for r in after_rows if r.get("is_active")]
    offerable_after = [r for r in active_after if r.get("approval_status") == "approved"]
    pending_after = [r for r in active_after if r.get("approval_status") == "pending_review"]






    protected_violations = []
    for r_before in raw_rows:
        eid = r_before["exercise_id"]
        r_after = after_by_id[eid]
        for col in PROTECTED_WORKFLOW_AND_MEDIA_COLUMNS:
            if r_before.get(col) != r_after.get(col):
                protected_violations.append((eid, col, r_before.get(col), r_after.get(col)))
    if protected_violations:
        raise CandidateError(f"Forbidden protected column mutations: {protected_violations[:10]}")

    for eid, orig_fp in before_verified_fps.items():
        r_after = after_by_id[eid]
        if verified_video_fingerprint(r_after) != orig_fp:
            raise CandidateError(f"Verified instruction fingerprint changed: {eid}")

    patch_records = []
    col_change_counts: Counter[str] = Counter()
    for r_before in raw_rows:
        eid = r_before["exercise_id"]
        r_after = after_by_id[eid]
        b_sha = before_hashes[eid]
        a_sha = canonical_clinical_sha256(r_after)
        if b_sha == a_sha:
            continue
        changed_cols = sorted(c for c in CANONICAL_CLINICAL_COLUMNS if r_before.get(c) != r_after.get(c))
        for c in changed_cols:
            col_change_counts[c] += 1
        patch_records.append({
            "exercise_id": eid,
            "guard_before_version": r_before.get("version"),
            "guard_before_content_sha256": b_sha,
            "after_content_sha256": a_sha,
            "changed_columns": changed_cols,
        })

    spec_counts = Counter(r["specialty"] for r in offerable_after)
    manifest = {
        "remediated_scope_rows": len(remediated_ids),
        "passthrough_rows": len(passthrough_ids),
        "passthrough_clinical_validation_claimed": False,
        "revision_ledger_sha256": revision_ledger.ledger_sha256,
        "revision_ledger_status_counts": revision_ledger.status_counts,
        "verified_instruction_content_files": revision_ledger.verified_source_files,
        "remediation_scope_sha256": remediation_scope.scope_sha256,
        "historical_csv_sha256": lineage_bundle.receipts[0].sha256,
        "v5_csv_sha256": lineage_bundle.receipts[1].sha256,
        "candidate_output": "candidate.jsonl",
        "population_after": {
            "total": len(after_rows),
            "active": len(active_after),
            "offerable": len(offerable_after),
            "active_pending_review": len(pending_after),
            "inactive": len(after_rows) - len(active_after),
            "active_verified_videos": len(before_verified_fps),
            "specialties": len(spec_counts),
            "min_offerable_per_specialty": min(spec_counts.values(), default=0),
        },
        "modified_rows_count": len(patch_records),
        "duplicates_safely_retired": len(retire_to_keep),
        "duplicates_retained_active": len(adjudicated_dups) - len(retire_to_keep),
        "column_change_counts": dict(col_change_counts),
        "records": patch_records,
    }
    if pr87_ledgers is not None:
        manifest['pr87_remediation_counts'] = dict(pr87_counts)
        manifest['pr87_ledger_receipts'] = {
            'correction': pr87_ledgers.correction_ledger_sha256,
            'hold': pr87_ledgers.hold_dispositions_sha256,
            'evidence': pr87_ledgers.evidence_dispositions_sha256,
        }
        manifest['full_registry_clinical_validation_claimed'] = False
        manifest['passthrough_rows_semantics'] = 'Rows outside the original scope, processed only by the separately pinned PR87 ledger; unmatched source rows unchanged.'
    if auto_bib_ledger is not None:
        manifest['auto_bibliography_counts'] = dict(auto_bib_counts)
        manifest['auto_bibliography_receipts'] = {
            'ledger_sha256': auto_bib_ledger.ledger_sha256,
            'manifest_sha256': auto_bib_ledger.manifest_sha256,
        }
    duplicate_report = {"summary": dict(Counter(d["decision"] for d in dup_decisions)),
                        "retired_map": retire_to_keep, "decisions": dup_decisions}
    return after_rows, manifest, duplicate_report
