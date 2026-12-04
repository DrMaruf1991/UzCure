"""Content-pinned PR87 v1262 source-remediation loader and fail-closed applier (V14).

Pins and cryptographically verifies all three independent Astra PR87 ledgers:
  1. pr87-source-correction-ledger.jsonl (5,570 matched PR87 rows; 482 Wave22 absent)
  2. pr87-hold-conflict-dispositions.jsonl (75 unique hold-conflict rows: 74 withhold
     contradicted numeric hold while preserving action; 1 V1262_W21_209 whole-row hold)
  3. pr87-evidence-dispositions.json (22 population-mismatched PMID assignments across
     16 male pelvic rows: preserve bibliographic provenance, suppress direct applicability)

Fail-closed guarantees:
  - Missing file or SHA-256 mismatch on any ledger -> raises PR87RemediationInputError.
  - Row canonical before_sha256 or instruction content_hashes mismatch -> raises
    PR87RemediationInputError before any artifact publication.
  - 482 Wave22 rows (absent nine w22_data_* modules) are NEVER inferred or mutated;
    preserved byte-for-byte as an explicit unresolved source boundary.
  - 125 rewritten RPE rows receive NO fabricated replacement scale/target; unverified
    rewritten numeric RPE is withheld via the existing maintained engine marker
    ``intensity_exertion`` (``withheld_unverified_generated_numeric_rpe``).
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

EXPECTED_PR87_CORRECTION_LEDGER_SHA256 = (
    "e33252d0c448d08dff6545ad1c9ef260f8e56591f4abf35881cb4d5fba1c906b"
)
EXPECTED_PR87_HOLD_DISPOSITIONS_SHA256 = (
    "ae4d28a63e0893843012f93a0f2437cc18fed9ee1859366fd7d33cc9c4aacde0"
)
EXPECTED_PR87_EVIDENCE_DISPOSITIONS_SHA256 = (
    "a345a847774354c920907a793a17e6e6d96389e7f87748321f77b9dfe734a84a"
)

HOLD_WITHHOLD_NUMERIC_DISPOSITION = (
    "withhold_supplied_scalar_and_range_from_numeric_prescription_preserve_recorded_action_and_all_qualifiers"
)
HOLD_WHOLE_ROW_UNAVAILABLE_DISPOSITION = (
    "conflicting_explicit_actions_no_automatic_maneuver_selection"
)
RPE_UNVERIFIED_FLAG = "unverified_scale_conversion_no_numeric_replacement"

_HOLD_CLAUSE_PATTERNS = {
    "en": re.compile(r",\s*hold\s+\d+(?:-\d+)?\s*s\b", re.I),
    "ru": re.compile(r",\s*удержание\s+\d+(?:-\d+)?\s*с\b", re.I),
    "uz-Latn": re.compile(r",\s*\d+(?:-\d+)?\s*s\s+ushlab\s+turish\b", re.I),
    "uz-Cyrl": re.compile(r",\s*\d+(?:-\d+)?\s*с\s+ушлаб\s+туриш\b", re.I),
}

_INTENSITY_SOURCE_PATHS = [
    "dosage_ranges.rpe_min",
    "dosage_ranges.rpe_max",
    "clinical_profile.fitt_vp.intensity.rpe_max",
    "clinical_profile.fitt_vp.intensity.perceived_exertion",
    "clinical_profile.fitt_vp.intensity.heart_rate_target",
    "clinical_profile.fitt_vp.dosage_descriptions",
]


class PR87RemediationInputError(RuntimeError):
    """Raised fail-closed on missing/mismatched PR87 ledgers or row content drift."""


@dataclass(frozen=True)
class PinnedPR87Ledgers:
    correction_ledger_path: Path
    correction_ledger_sha256: str
    hold_dispositions_path: Path
    hold_dispositions_sha256: str
    evidence_dispositions_path: Path
    evidence_dispositions_sha256: str


@dataclass(frozen=True)
class VerifiedPR87Ledgers:
    correction_ledger_sha256: str
    hold_dispositions_sha256: str
    evidence_dispositions_sha256: str
    corrections_by_id: dict[str, dict[str, Any]]
    hold_dispositions_by_id: dict[str, dict[str, Any]]
    evidence_dispositions_by_id: dict[str, list[dict[str, Any]]]


def canonical_full_row_sha256(row: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(
            row, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    ).hexdigest()


def _verify_file_sha256(path: Path, expected_sha: str, label: str) -> bytes:
    p = Path(path)
    if not p.is_file():
        raise PR87RemediationInputError(f"Missing pinned PR87 {label}: {p}")
    raw = p.read_bytes()
    actual = hashlib.sha256(raw).hexdigest()
    exp = expected_sha.strip().lower()
    if actual != exp:
        raise PR87RemediationInputError(
            f"PR87 {label} SHA-256 mismatch for {p}: expected {exp}, got {actual}"
        )
    return raw


_REST_NUMERIC_PATHS = {("dosage_ranges", name) for name in ("rest_sec", "rest_seconds")} | {
    ("clinical_profile", "fitt_vp", name) for name in ("rest_sec", "rest_seconds")}
_REST_LABELS = {"en": ("rest", "s"), "ru": ("отдых", "с"),
                "uz-Latn": ("dam", "s"), "uz-Cyrl": ("дам", "s")}
_REST_TEXT_PATHS = {("clinical_profile", "fitt_vp", "dosage_descriptions", loc)
                    for loc in _REST_LABELS}
_KNOWN_REVIEW_FLAGS = {RPE_UNVERIFIED_FLAG, "alias_only_not_independent_adjudication_of_maneuver",
    "source_action_conflict_candidates", "explicit_action_hold_outside_constructor_range_no_numeric_release"}


def _valid_digest(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _validate_correction(rec):
    eid = rec.get("id")
    if not isinstance(eid, str) or not eid or eid != eid.strip() or not _valid_digest(rec.get("before_sha256")):
        raise PR87RemediationInputError("Invalid correction identity or before hash")
    hashes = rec.get("content_hashes")
    if not isinstance(hashes, dict) or not hashes or any(
        loc not in {"en", "ru", "uz", "uz-Latn", "uz-Cyrl"} or not _valid_digest(digest)
        for loc, digest in hashes.items()
    ):
        raise PR87RemediationInputError(f"Invalid instruction hash contract on {eid}")
    flags = rec.get("clinical_review", [])
    if not isinstance(flags, list) or any(flag not in _KNOWN_REVIEW_FLAGS for flag in flags):
        raise PR87RemediationInputError(f"Unknown clinical review flag on {eid}")
    source = rec.get("source") or {}
    edits = rec.get("edits") or []
    if not isinstance(source, dict) or not isinstance(edits, list):
        raise PR87RemediationInputError(f"Invalid correction schema on {eid}")
    paths = set()
    rest_paths = set()
    for edit in edits:
        if not isinstance(edit, dict) or set(edit) != {"kind", "path", "before", "after"}:
            raise PR87RemediationInputError(f"Invalid edit schema on {eid}")
        path = edit["path"]
        if not isinstance(path, list) or not path or not all(isinstance(k, str) for k in path):
            raise PR87RemediationInputError(f"Invalid edit path on {eid}")
        path = tuple(path)
        if path in paths:
            raise PR87RemediationInputError(f"Duplicate edit path on {eid}: {path}")
        paths.add(path)
        kind, before, after = edit["kind"], edit["before"], edit["after"]
        valid = False
        if kind == "restore_rest":
            rest = source.get("rest_sec")
            source_id = source.get("exercise_id")
            if type(rest) is not int or rest < 0 or not isinstance(source_id, str) or not source_id:
                raise PR87RemediationInputError(f"Missing recorded rest provenance on {eid}")
            generated = max(15, rest + int(hashlib.md5(source_id.encode()).hexdigest()[:6], 16) % 4 * 5)
            if path in _REST_NUMERIC_PATHS:
                valid = type(before) is int and type(after) is int and before == generated and after == rest
            elif path in _REST_TEXT_PATHS and isinstance(before, str) and isinstance(after, str):
                label, unit = _REST_LABELS[path[-1]]
                # The pinned Uzbek Cyrillic producer preserves SI Latin s in some rows.
                units = ("s", "с") if path[-1] == "uz-Cyrl" else (unit,)
                clauses = [(f"; {label} {generated} {u};", f"; {label} {rest} {u};") for u in units]
                matches = [(old, new) for old, new in clauses if before.count(old) == 1]
                valid = len(matches) == 1 and after == before.replace(*matches[0], 1)
            rest_paths.add(path)
        elif kind == "drop_generated_time":
            sets = source.get("sets_range")
            if isinstance(sets, list) and len(sets) == 2 and all(type(v) is int and v >= 0 for v in sets):
                low = max(3, sets[0] * 2)
                generated = f"{low}-{max(low + 2, sets[1] * 4)} min"
                valid = (path == ("clinical_profile", "fitt_vp", "time")
                         and "duration_min_range" in source and source["duration_min_range"] is None
                         and before == generated and after is None)
        elif kind == "redundant_upper_bound_scalar":
            hold = source.get("hold_sec_range")
            valid = (path == ("dosage_ranges", "hold_seconds") and isinstance(hold, list)
                     and len(hold) == 2 and all(type(v) is int and v >= 0 for v in hold)
                     and hold[0] < hold[1] and type(before) is int and before == hold[1] and after is None)
        if not valid:
            raise PR87RemediationInputError(f"Unknown or unsupported edit semantics on {eid}: {kind!r} {path!r}")
    if rest_paths and rest_paths != _REST_NUMERIC_PATHS | _REST_TEXT_PATHS:
        raise PR87RemediationInputError(f"Incomplete rest alias/localization correction on {eid}")


def validate_pr87_coverage(ledgers, authorized_ids):
    """Every supplied decision must be used on the separately authorized origin."""
    corrections = set(ledgers.corrections_by_id)
    secondary = set(ledgers.hold_dispositions_by_id) | set(ledgers.evidence_dispositions_by_id)
    if secondary - corrections:
        raise PR87RemediationInputError("Hold/evidence decisions lack a matched correction source")
    if (corrections | secondary) - set(authorized_ids):
        raise PR87RemediationInputError("PR87 ledger contains orphan or unauthorized-origin identities")


def load_verified_pr87_ledgers(pins: PinnedPR87Ledgers) -> VerifiedPR87Ledgers:
    raw_corr = _verify_file_sha256(
        pins.correction_ledger_path, pins.correction_ledger_sha256, "correction ledger"
    )
    raw_hold = _verify_file_sha256(
        pins.hold_dispositions_path, pins.hold_dispositions_sha256, "hold dispositions"
    )
    raw_evid = _verify_file_sha256(
        pins.evidence_dispositions_path, pins.evidence_dispositions_sha256, "evidence dispositions"
    )

    corrections_by_id: dict[str, dict[str, Any]] = {}
    for line in raw_corr.decode("utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        _validate_correction(rec)
        eid = rec["id"]
        if eid in corrections_by_id:
            raise PR87RemediationInputError(f"Duplicate id in PR87 correction ledger: {eid}")
        corrections_by_id[eid] = rec

    hold_dispositions_by_id: dict[str, dict[str, Any]] = {}
    for line in raw_hold.decode("utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        eid = rec["id"]
        if eid in hold_dispositions_by_id:
            raise PR87RemediationInputError(f"Duplicate id in PR87 hold dispositions: {eid}")
        if not _valid_digest(rec.get("before_sha256")):
            raise PR87RemediationInputError(f"Invalid hold before hash on {eid}")
        if rec.get("disposition") not in (
            HOLD_WITHHOLD_NUMERIC_DISPOSITION,
            HOLD_WHOLE_ROW_UNAVAILABLE_DISPOSITION,
        ):
            raise PR87RemediationInputError(
                f"Unknown hold disposition on {eid}: {rec.get('disposition')!r}"
            )
        hold_dispositions_by_id[eid] = rec

    evid_doc = json.loads(raw_evid.decode("utf-8"))
    evidence_dispositions_by_id: dict[str, list[dict[str, Any]]] = {}
    records = evid_doc.get("records")
    if not isinstance(records, list):
        raise PR87RemediationInputError("Evidence dispositions require a records list")
    seen_evidence = set()
    for rec in records:
        eid = rec["id"]
        key = (eid, rec.get("pmid"))
        if (not _valid_digest(rec.get("row_sha256")) or not isinstance(key[1], str)
                or not key[1].isdigit() or key in seen_evidence
                or rec.get("permitted_use") != "literature_metadata_only_without_claim_of_direct_support_for_male_intervention_or_dose"
                or not isinstance(rec.get("reason"), str) or not rec["reason"].strip()):
            raise PR87RemediationInputError(f"Invalid or duplicate evidence disposition on {eid}")
        seen_evidence.add(key)
        evidence_dispositions_by_id.setdefault(eid, []).append(rec)

    return VerifiedPR87Ledgers(
        correction_ledger_sha256=pins.correction_ledger_sha256.strip().lower(),
        hold_dispositions_sha256=pins.hold_dispositions_sha256.strip().lower(),
        evidence_dispositions_sha256=pins.evidence_dispositions_sha256.strip().lower(),
        corrections_by_id=corrections_by_id,
        hold_dispositions_by_id=hold_dispositions_by_id,
        evidence_dispositions_by_id=evidence_dispositions_by_id,
    )


def _ensure_audit(row: dict[str, Any]) -> list[dict[str, Any]]:
    cp = row.setdefault("clinical_profile", {})
    audit = cp.setdefault("remediation_audit", [])
    return audit


def _set_nested(row: dict[str, Any], path: list[str], expected_before: Any, new_val: Any, eid: str) -> None:
    cur: Any = row
    for key in path[:-1]:
        if not isinstance(cur, dict) or key not in cur:
            raise PR87RemediationInputError(f"Missing path {path!r} on {eid}")
        cur = cur[key]
    leaf = path[-1]
    actual = cur.get(leaf)
    if actual != expected_before:
        raise PR87RemediationInputError(
            f"PR87 before-value drift on {eid} at {path!r}: expected {expected_before!r}, got {actual!r}"
        )
    if new_val is None and path == ["dosage_ranges", "hold_seconds"]:
        cur.pop(leaf, None)
    else:
        cur[leaf] = new_val


def apply_pr87_ledgers_to_row(
    row: dict[str, Any],
    ledgers: VerifiedPR87Ledgers,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Apply pinned PR87 corrections, hold dispositions, RPE withholdings, and evidence
    applicability dispositions to a single PR87 v1262 row.

    Rows absent from ``corrections_by_id`` (the 482 Wave22 rows with missing source modules)
    are returned byte-for-byte unchanged with ``disposition='unmapped_wave22_preserved'``.
    """
    eid = str(row.get("exercise_id") or "")
    corr = ledgers.corrections_by_id.get(eid)
    if corr is None:
        # 482 Wave22 rows: do NOT infer corrections!
        return copy.deepcopy(row), {"disposition": "unmapped_wave22_preserved", "modified": False}

    _validate_correction(corr)

    # Fail-closed exact canonical row hash and instruction locale hashes
    actual_before_sha = canonical_full_row_sha256(row)
    if actual_before_sha != corr["before_sha256"]:
        raise PR87RemediationInputError(
            f"PR87 row before_sha256 drift on {eid}: expected {corr['before_sha256']}, got {actual_before_sha}"
        )
    instrs = row.get("instructions") or {}
    for loc, expected_h in (corr.get("content_hashes") or {}).items():
        actual_h = hashlib.sha256(str(instrs.get(loc) or "").encode("utf-8")).hexdigest()
        if actual_h != expected_h:
            raise PR87RemediationInputError(
                f"PR87 instruction digest drift on {eid} locale={loc!r}: expected {expected_h}, got {actual_h}"
            )

    hold_disp = ledgers.hold_dispositions_by_id.get(eid)
    evid_disps = ledgers.evidence_dispositions_by_id.get(eid) or []
    # A decision cannot silently refer to a publication absent from this source row.
    row_pmids = {str(p) for p in row.get("evidence_pmids") or ()}
    row_pmids.update(str(src.get("pmid")) for src in
                     (row.get("evidence_provenance") or {}).get("sources") or ()
                     if isinstance(src, dict) and src.get("pmid") is not None)
    if any(str(ed.get("pmid")) not in row_pmids for ed in evid_disps):
        raise PR87RemediationInputError(f"Evidence disposition references absent source PMID on {eid}")
    for edit in corr.get("edits") or ():
        if edit["kind"] == "redundant_upper_bound_scalar":
            dr = row.get("dosage_ranges") or {}
            hold = (corr.get("source") or {}).get("hold_sec_range")
            if ([dr.get("hold_min"), dr.get("hold_max")] != hold
                    or type(dr.get("hold_min")) is not int or type(dr.get("hold_max")) is not int
                    or not dr["hold_min"] < dr["hold_max"] == edit["before"]):
                raise PR87RemediationInputError(f"Uncorroborated source hold range on {eid}")
    flags = set(corr.get("clinical_review") or ())
    edits = corr.get("edits") or []

    # Check if row has zero edits, zero hold dispositions, zero RPE flag, zero evidence dispositions
    if not edits and hold_disp is None and RPE_UNVERIFIED_FLAG not in flags and not evid_disps:
        return copy.deepcopy(row), {"disposition": "pr87_zero_edits_preserved", "modified": False}

    out = copy.deepcopy(row)
    audit = _ensure_audit(out)
    stats: dict[str, Any] = {
        "disposition": "pr87_remediated",
        "modified": False,
        "rest_restored": False,
        "time_dropped": False,
        "hold_alias_removed": False,
        "hold_numeric_withheld": False,
        "hold_whole_row_held": False,
        "rpe_withheld": False,
        "evidence_withheld_count": 0,
    }

    # 1. Apply pinned mechanical edits (rest jitter restoration, fabricated fitt_vp.time drop,
    #    and non-conflicting hold alias removal ONLY when NOT in hold_dispositions!)
    for ed in edits:
        kind = ed["kind"]
        path = ed["path"]
        if kind == "redundant_upper_bound_scalar" and hold_disp is not None:
            # Handled by explicit hold conflict disposition below — NEVER release conflicting range!
            continue
        _set_nested(out, path, ed["before"], ed["after"], eid)
        audit.append(
            {
                "rule": f"pr87_{kind}",
                "path": ".".join(str(x) for x in path),
                "old": ed["before"],
                "new": ed["after"],
                "ledger_sha256": ledgers.correction_ledger_sha256,
            }
        )
        stats["modified"] = True
        if kind == "restore_rest":
            stats["rest_restored"] = True
        elif kind == "drop_generated_time":
            stats["time_dropped"] = True
        elif kind == "redundant_upper_bound_scalar":
            stats["hold_alias_removed"] = True

    # 2. Apply pinned hold-conflict dispositions (74 numeric withhold + 1 V1262_W21_209 whole-row hold)
    if hold_disp is not None:
        if hold_disp["before_sha256"] != actual_before_sha:
            raise PR87RemediationInputError(
                f"PR87 hold disposition before_sha256 mismatch on {eid}"
            )
        dr = out.get("dosage_ranges") or {}
        archived_hold = {
            "default_hold": out.get("default_hold"),
            "hold_min": dr.get("hold_min"),
            "hold_max": dr.get("hold_max"),
            "hold_seconds": dr.get("hold_seconds"),
            "constructor_hold_range": hold_disp.get("constructor_hold_range"),
            "discrepant_action_phrases": hold_disp.get("discrepant_action_phrases"),
            "disposition": hold_disp["disposition"],
            "ledger_sha256": ledgers.hold_dispositions_sha256,
        }
        out["default_hold"] = None
        for hk in ("hold_min", "hold_max", "hold_seconds"):
            dr.pop(hk, None)
        dd = ((out.get("clinical_profile") or {}).get("fitt_vp") or {}).get("dosage_descriptions")
        if isinstance(dd, dict):
            for loc, pat in _HOLD_CLAUSE_PATTERNS.items():
                if isinstance(dd.get(loc), str):
                    dd[loc] = pat.sub("", dd[loc])
        audit.append({"rule": "pr87_hold_conflict_numeric_withheld", **archived_hold})
        stats["modified"] = True
        stats["hold_numeric_withheld"] = True

        if hold_disp["disposition"] == HOLD_WHOLE_ROW_UNAVAILABLE_DISPOSITION:
            wna = out["clinical_profile"].setdefault("withheld_numeric_authority", {})
            wna["hold"] = {
                "status": "withheld_narrative_default_hold_conflict",
                "reason": HOLD_WHOLE_ROW_UNAVAILABLE_DISPOSITION,
                "discrepant_action_phrases": hold_disp.get("discrepant_action_phrases"),
                "constructor_hold_range": hold_disp.get("constructor_hold_range"),
            }
            stats["hold_whole_row_held"] = True
        else:
            # Dedicated typed dimension-only marker for the 74 contradicted numeric hold rows:
            # preserves complete action & selectability (prescription_hold=None) while enforcing
            # hold_seconds rejection across normalization, checker, and render!
            wna = out["clinical_profile"].setdefault("withheld_numeric_authority", {})
            wna["hold_numeric"] = {
                "status": "withheld_contradicted_numeric_hold_bounds",
                "scope": "dimension_only_hold_authority",
                "source_paths": [
                    "default_hold",
                    "dosage_ranges.hold_min",
                    "dosage_ranges.hold_max",
                    "dosage_ranges.hold_seconds",
                    "clinical_profile.fitt_vp.dosage_descriptions",
                ],
            }

    # 3. Withhold unverified rewritten numeric RPE (125 rows — NO fabricated scale/target!)
    if RPE_UNVERIFIED_FLAG in flags:
        dr = out.get("dosage_ranges") or {}
        fitt = (out.get("clinical_profile") or {}).get("fitt_vp") or {}
        fint = fitt.get("intensity") if isinstance(fitt.get("intensity"), dict) else {}
        archived_rpe = {
            "rewritten_dosage_ranges_rpe_min": dr.pop("rpe_min", None),
            "rewritten_dosage_ranges_rpe_max": dr.pop("rpe_max", None),
            "rewritten_fitt_intensity": copy.deepcopy(fint),
            "original_constructor_rpe_range": (corr.get("source") or {}).get("rpe_range"),
            "ledger_sha256": ledgers.correction_ledger_sha256,
        }
        if isinstance(fint, dict):
            fint.pop("rpe_min", None)
            fint.pop("rpe_max", None)
        wna = out["clinical_profile"].setdefault("withheld_numeric_authority", {})
        wna["intensity_exertion"] = {
            "status": "withheld_unverified_generated_numeric_rpe",
            "scope": "dimension_only_intensity_authority",
            "source_paths": list(_INTENSITY_SOURCE_PATHS),
        }
        audit.append({"rule": "pr87_unverified_rpe_scale_conversion_withheld", **archived_rpe})
        stats["modified"] = True
        stats["rpe_withheld"] = True

    # 4. Population-mismatched evidence dispositions (22 assignments across 16 male pelvic rows):
    #    preserve bibliographic provenance in evidence_provenance.sources, suppress direct applicability.
    if evid_disps:
        withheld_pmids = []
        for ed in evid_disps:
            if ed["row_sha256"] != actual_before_sha:
                raise PR87RemediationInputError(
                    f"PR87 evidence disposition row_sha256 mismatch on {eid}"
                )
            withheld_pmids.append(str(ed["pmid"]))
        withheld_set = set(withheld_pmids)

        old_pmids = list(out.get("evidence_pmids") or ())
        remaining_pmids = [str(p) for p in old_pmids if str(p) not in withheld_set]
        out["evidence_pmids"] = remaining_pmids

        ep = out.get("evidence_provenance")
        if isinstance(ep, dict):
            ep["withheld_direct_applicability_pmids"] = sorted(withheld_set)
            for src_entry in ep.get("sources") or ():
                if isinstance(src_entry, dict) and str(src_entry.get("pmid")) in withheld_set:
                    match_ed = next(e for e in evid_disps if str(e["pmid"]) == str(src_entry["pmid"]))
                    src_entry["direct_applicability"] = "withheld_population_mismatch"
                    src_entry["permitted_use"] = match_ed["permitted_use"]
                    src_entry["applicability_reason"] = match_ed["reason"]

        old_ev_src = out.get("evidence_source")
        if isinstance(old_ev_src, str) and any(
            re.search(rf"(?<!\d){re.escape(p)}(?!\d)", old_ev_src) for p in withheld_set
        ):
            if remaining_pmids and isinstance(ep, dict):
                rem_src = next(
                    (
                        s
                        for s in (ep.get("sources") or ())
                        if isinstance(s, dict) and str(s.get("pmid")) == remaining_pmids[0]
                    ),
                    None,
                )
                if rem_src:
                    out["evidence_source"] = (
                        f"PubMed PMID:{rem_src['pmid']} ({rem_src.get('journal', '')} {rem_src.get('year', '')})".strip()
                    )
                else:
                    out["evidence_source"] = None
            else:
                out["evidence_source"] = None

        audit.append(
            {
                "rule": "pr87_population_mismatched_evidence_direct_applicability_withheld",
                "withheld_pmids": sorted(withheld_set),
                "old_evidence_pmids": old_pmids,
                "new_evidence_pmids": remaining_pmids,
                "old_evidence_source": old_ev_src,
                "new_evidence_source": out.get("evidence_source"),
                "ledger_sha256": ledgers.evidence_dispositions_sha256,
            }
        )
        stats["modified"] = True
        stats["evidence_withheld_count"] = len(withheld_set)

    return out, stats


EXPECTED_PR87_AUTO_BIB_LEDGER_SHA256 = (
    "eeb1c84d57c3a577689a1a8b2c84d29d15fbd1a9e5b27cf99b7090859cb8179d"
)
EXPECTED_PR87_AUTO_BIB_MANIFEST_SHA256 = (
    "6de73475706eb1a05470c75fd50a9b289d1c6bd568b5200296bd97418d8396ae"
)
_ALLOWED_AUTO_BIB_MODES = frozenset({"condition", "fallback"})
_ALLOWED_AUTO_BIB_APPLICABILITY = frozenset({"unqualified_automatic_assignment"})


@dataclass(frozen=True)
class PinnedAutoBibliographyLedger:
    ledger_path: Path
    ledger_sha256: str
    manifest_path: Path
    manifest_sha256: str


@dataclass(frozen=True)
class VerifiedAutoBibliographyLedger:
    ledger_sha256: str
    manifest_sha256: str
    entries_by_id: dict[str, dict[str, Any]]
    manifest_counts: dict[str, Any]


def _is_nonneg_int(val: Any) -> bool:
    return type(val) is int and val >= 0


def _verify_regular_file_sha256(path: Path, expected_sha: str, label: str) -> bytes:
    p = Path(path)
    if p.is_symlink() or not p.is_file():
        raise PR87RemediationInputError(f"Regular input file required for PR87 {label}: {p}")
    if not _valid_digest(expected_sha.strip().lower()):
        raise PR87RemediationInputError(f"Invalid SHA-256 format for PR87 {label}")
    raw = p.read_bytes()
    actual = hashlib.sha256(raw).hexdigest()
    exp = expected_sha.strip().lower()
    if actual != exp:
        raise PR87RemediationInputError(
            f"PR87 {label} SHA-256 mismatch for {p}: expected {exp}, got {actual}"
        )
    return raw


def _canonical_json_sha256(obj: Any) -> str:
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    ).hexdigest()


def load_verified_auto_bibliography_ledger(
    pins: PinnedAutoBibliographyLedger,
) -> VerifiedAutoBibliographyLedger:
    """Load and cryptographically verify the PR87 automatic bibliography ledger and manifest.

    Same-byte read & verify; enforces:
    - Closed direct_applicability enum ('unqualified_automatic_assignment' only;
      no self-authored qualification receipts).
    - Closed assignment_mode enum ('condition', 'fallback').
    - Strict non-bool nonnegative integer counts and closed manifest schemas
      (historical schema_version=1 or fresh-baseline manifest).
    - Contiguous 0-based non-bool integer producer_index (audit sequence only, never
      used to grant authority).
    - Valid 64-hex digests for row_sha256, instructions_sha256, before_assignment_sha256,
      raw_json_without_line_ending_sha256, and per-assignment bibliographic_record_sha256.
    """
    raw_ledger = _verify_regular_file_sha256(
        pins.ledger_path, pins.ledger_sha256, "automatic bibliography ledger"
    )
    raw_manifest = _verify_regular_file_sha256(
        pins.manifest_path, pins.manifest_sha256, "automatic bibliography manifest"
    )
    manifest_doc = json.loads(raw_manifest.decode("utf-8"))
    if not isinstance(manifest_doc, dict):
        raise PR87RemediationInputError("Invalid PR87 automatic bibliography manifest object")
    exp_ledger_sha = pins.ledger_sha256.strip().lower()

    manifest_expected_rows: int | None = None
    manifest_expected_assignments: int | None = None
    manifest_expected_modes: dict[str, int] = {}
    manifest_counts: dict[str, Any] = {}

    if type(manifest_doc.get("schema_version")) is int and manifest_doc.get("schema_version") == 1:
        if manifest_doc.get("ledger_sha256") != exp_ledger_sha:
            raise PR87RemediationInputError(
                "PR87 automatic bibliography manifest ledger_sha256 does not match pinned ledger SHA-256"
            )
        rows_val = manifest_doc.get("rows")
        if not _is_nonneg_int(rows_val):
            raise PR87RemediationInputError("PR87 automatic bibliography manifest rows must be a nonnegative int")
        manifest_expected_rows = rows_val
        counts_doc = manifest_doc.get("counts")
        if not isinstance(counts_doc, dict):
            raise PR87RemediationInputError("PR87 automatic bibliography manifest requires counts object")
        assign_val = counts_doc.get("assignments")
        if not _is_nonneg_int(assign_val):
            raise PR87RemediationInputError(
                "PR87 automatic bibliography manifest counts.assignments must be a nonnegative int"
            )
        manifest_expected_assignments = assign_val
        for m in _ALLOWED_AUTO_BIB_MODES:
            if m in counts_doc:
                mv = counts_doc[m]
                if not _is_nonneg_int(mv):
                    raise PR87RemediationInputError(
                        f"PR87 automatic bibliography manifest counts.{m} must be a nonnegative int"
                    )
                manifest_expected_modes[m] = mv
        manifest_counts = dict(counts_doc)
    elif (
        isinstance(manifest_doc.get("ledgers"), dict)
        and isinstance(manifest_doc.get("capture_hashes"), dict)
        and isinstance(manifest_doc.get("fields_permitted_to_differ"), list)
    ):
        led_meta = manifest_doc["ledgers"].get("pr87-automatic-bibliography-ledger.jsonl")
        if not isinstance(led_meta, dict) or led_meta.get("fresh_file_sha256") != exp_ledger_sha:
            raise PR87RemediationInputError(
                "Fresh baseline manifest pr87-automatic-bibliography-ledger.jsonl fresh_file_sha256 mismatch"
            )
        rec_val = led_meta.get("records")
        if not _is_nonneg_int(rec_val):
            raise PR87RemediationInputError(
                "Fresh baseline manifest pr87-automatic-bibliography-ledger.jsonl records must be a nonnegative int"
            )
        manifest_expected_rows = rec_val
        manifest_counts = dict(led_meta)
    else:
        raise PR87RemediationInputError("Unrecognized PR87 automatic bibliography manifest schema")

    entries_by_id: dict[str, dict[str, Any]] = {}
    total_assignments = 0
    mode_counts = {"condition": 0, "fallback": 0}
    expected_idx = 0
    for line in raw_ledger.decode("utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        if not isinstance(rec, dict):
            raise PR87RemediationInputError("Non-dict entry in PR87 automatic bibliography ledger")
        eid = rec.get("exercise_id")
        if not isinstance(eid, str) or not eid or eid != eid.strip() or eid in entries_by_id:
            raise PR87RemediationInputError(f"Invalid or duplicate exercise_id in auto-bib ledger: {eid!r}")
        mode = rec.get("assignment_mode")
        if mode not in _ALLOWED_AUTO_BIB_MODES:
            raise PR87RemediationInputError(f"Invalid assignment_mode on {eid}: {mode!r}")
        mode_counts[mode] += 1
        pidx = rec.get("producer_index")
        if not _is_nonneg_int(pidx) or pidx != expected_idx:
            raise PR87RemediationInputError(
                f"Invalid or non-contiguous producer_index on {eid}: expected {expected_idx}, got {pidx!r}"
            )
        expected_idx += 1
        for hk in (
            "row_sha256",
            "instructions_sha256",
            "before_assignment_sha256",
            "raw_json_without_line_ending_sha256",
        ):
            if not _valid_digest(rec.get(hk)):
                raise PR87RemediationInputError(f"Invalid {hk} on {eid} in auto-bib ledger")
        assignments = rec.get("assignments")
        if not isinstance(assignments, list) or not assignments:
            raise PR87RemediationInputError(f"Empty or invalid assignments list on {eid}")
        seen_pmids: set[str] = set()
        for a in assignments:
            if not isinstance(a, dict):
                raise PR87RemediationInputError(f"Non-dict assignment entry on {eid}")
            pm = a.get("pmid")
            if not isinstance(pm, str) or not pm.isdigit() or pm in seen_pmids:
                raise PR87RemediationInputError(f"Invalid or duplicate pmid {pm!r} on {eid}")
            seen_pmids.add(pm)
            if not _valid_digest(a.get("bibliographic_record_sha256")):
                raise PR87RemediationInputError(f"Invalid bibliographic_record_sha256 on {eid} pmid={pm}")
            da = a.get("direct_applicability")
            if da not in _ALLOWED_AUTO_BIB_APPLICABILITY:
                raise PR87RemediationInputError(
                    f"Unsupported direct_applicability {da!r} on {eid} pmid={pm}; "
                    "only 'unqualified_automatic_assignment' is permitted in this repair"
                )
            total_assignments += 1
        entries_by_id[eid] = rec

    if manifest_expected_rows != len(entries_by_id):
        raise PR87RemediationInputError(
            f"Auto-bib manifest row count mismatch: expected {manifest_expected_rows}, got {len(entries_by_id)}"
        )
    if manifest_expected_assignments is not None and manifest_expected_assignments != total_assignments:
        raise PR87RemediationInputError(
            f"Auto-bib manifest assignment count mismatch: expected {manifest_expected_assignments}, got {total_assignments}"
        )
    for m, exp_m in manifest_expected_modes.items():
        if mode_counts[m] != exp_m:
            raise PR87RemediationInputError(
                f"Auto-bib manifest counts.{m} mismatch: expected {exp_m}, got {mode_counts[m]}"
            )
    return VerifiedAutoBibliographyLedger(
        ledger_sha256=exp_ledger_sha,
        manifest_sha256=pins.manifest_sha256.strip().lower(),
        entries_by_id=entries_by_id,
        manifest_counts=manifest_counts,
    )


def validate_auto_bibliography_coverage(
    auto_bib: VerifiedAutoBibliographyLedger,
    passthrough_ids: list[str],
) -> None:
    pt_set = set(passthrough_ids)
    led_set = set(auto_bib.entries_by_id)
    orphans = led_set - pt_set
    if orphans:
        raise PR87RemediationInputError(
            f"Orphan IDs in PR87 automatic bibliography ledger not in passthrough capture: {sorted(orphans)[:5]}"
        )
    missing = pt_set - led_set
    if missing:
        raise PR87RemediationInputError(
            f"PR87 passthrough rows missing from automatic bibliography ledger: {sorted(missing)[:5]}"
        )


def apply_auto_bibliography_to_row(
    raw_before_row: dict[str, Any],
    current_after_row: dict[str, Any],
    auto_bib: VerifiedAutoBibliographyLedger,
    *,
    raw_line_sha256: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Apply automatic bibliography & historical grade withholding to a single PR87 row.

    - Verifies raw_before_row against row_sha256, instructions_sha256,
      before_assignment_sha256, optional raw_line_sha256 (enforced by build_candidate.py
      from the exact verified capture bytes), exact unique PMID membership across
      evidence_pmids / evidence_provenance.pmids / evidence_provenance.sources, and
      per-source canonical bibliographic_record_sha256.
    - Modifies ONLY ('evidence_pmids', 'evidence_source', 'evidence_provenance').
    - Preserves evidence_level, evidence_provenance['evidence_level'], ['sources'],
      and ['pmids'] verbatim for audit.
    - Always marks automatic-origin rows to withhold the historical direct grade.
    """
    eid = str(raw_before_row.get("exercise_id") or "")
    entry = auto_bib.entries_by_id.get(eid)
    if entry is None:
        raise PR87RemediationInputError(f"Missing PR87 automatic bibliography entry for {eid}")

    actual_row_sha = canonical_full_row_sha256(raw_before_row)
    if actual_row_sha != entry["row_sha256"]:
        raise PR87RemediationInputError(
            f"PR87 auto-bib row_sha256 drift on {eid}: expected {entry['row_sha256']}, got {actual_row_sha}"
        )
    actual_instr_sha = _canonical_json_sha256(raw_before_row.get("instructions"))
    if actual_instr_sha != entry["instructions_sha256"]:
        raise PR87RemediationInputError(
            f"PR87 auto-bib instructions_sha256 drift on {eid}"
        )
    actual_before_assign_sha = _canonical_json_sha256(
        {
            "evidence_pmids": raw_before_row.get("evidence_pmids"),
            "evidence_source": raw_before_row.get("evidence_source"),
            "evidence_provenance": raw_before_row.get("evidence_provenance"),
        }
    )
    if actual_before_assign_sha != entry["before_assignment_sha256"]:
        raise PR87RemediationInputError(
            f"PR87 auto-bib before_assignment_sha256 drift on {eid}"
        )
    if raw_line_sha256 is not None and raw_line_sha256 != entry["raw_json_without_line_ending_sha256"]:
        raise PR87RemediationInputError(
            f"PR87 auto-bib raw_json_without_line_ending_sha256 drift on {eid}: "
            f"expected {entry['raw_json_without_line_ending_sha256']}, got {raw_line_sha256}"
        )

    raw_ep = raw_before_row.get("evidence_provenance")
    if not isinstance(raw_ep, dict):
        raise PR87RemediationInputError(f"Missing raw evidence_provenance dict on {eid}")
    raw_sources = raw_ep.get("sources")
    if not isinstance(raw_sources, list):
        raise PR87RemediationInputError(f"Missing or invalid evidence_provenance.sources list on {eid}")

    source_by_pmid: dict[str, dict[str, Any]] = {}
    for src in raw_sources:
        if not isinstance(src, dict):
            raise PR87RemediationInputError(f"Non-dict entry in evidence_provenance.sources on {eid}")
        spm = src.get("pmid")
        if not isinstance(spm, str) or not spm.isdigit() or spm in source_by_pmid:
            raise PR87RemediationInputError(f"Invalid or duplicate source pmid {spm!r} on {eid}")
        source_by_pmid[spm] = src

    raw_pmids_list = [str(p) for p in (raw_before_row.get("evidence_pmids") or ())]
    if len(raw_pmids_list) != len(set(raw_pmids_list)):
        raise PR87RemediationInputError(f"Duplicate PMIDs in raw evidence_pmids on {eid}")
    raw_pmids = set(raw_pmids_list)
    prov_pmids_list = [str(p) for p in (raw_ep.get("pmids") or ())]
    if len(prov_pmids_list) != len(set(prov_pmids_list)) or set(prov_pmids_list) != raw_pmids:
        raise PR87RemediationInputError(f"evidence_provenance.pmids mismatch on {eid}")

    ledger_pmids = {a["pmid"] for a in entry["assignments"]}
    if ledger_pmids != raw_pmids or ledger_pmids != set(source_by_pmid):
        raise PR87RemediationInputError(
            f"PR87 auto-bib PMID membership mismatch on {eid}: "
            f"ledger={sorted(ledger_pmids)}, row={sorted(raw_pmids)}, sources={sorted(source_by_pmid)}"
        )

    for a in entry["assignments"]:
        pm = a["pmid"]
        actual_bib_sha = _canonical_json_sha256(source_by_pmid[pm])
        if actual_bib_sha != a["bibliographic_record_sha256"]:
            raise PR87RemediationInputError(
                f"PR87 auto-bib bibliographic_record_sha256 mismatch on {eid} pmid={pm}: "
                f"expected {a['bibliographic_record_sha256']}, got {actual_bib_sha}"
            )

    unqualified_pmids = ledger_pmids
    out = copy.deepcopy(current_after_row)
    ep = out.get("evidence_provenance")
    if not isinstance(ep, dict):
        raise PR87RemediationInputError(f"Missing evidence_provenance dict on {eid}")

    existing_withheld = {
        str(p) for p in (ep.get("withheld_direct_applicability_pmids") or ()) if isinstance(p, str) and p.isdigit()
    }
    all_withheld = sorted(existing_withheld | unqualified_pmids)
    ep["withheld_direct_applicability_pmids"] = all_withheld
    ep["automatic_bibliography_assignment_mode"] = entry["assignment_mode"]

    old_pmids = [str(p) for p in (out.get("evidence_pmids") or ())]
    remaining_pmids = [p for p in old_pmids if p not in unqualified_pmids]
    out["evidence_pmids"] = remaining_pmids

    ev_src = out.get("evidence_source")
    if isinstance(ev_src, str) and any(
        re.search(rf"(?<!\d){re.escape(p)}(?!\d)", ev_src) for p in all_withheld
    ):
        out["evidence_source"] = None

    ep["historical_evidence_grade_disposition"] = {
        "status": "withhold_direct_claim",
        "reason": "unqualified_historical_automatic_grade",
        "assignment_mode": entry["assignment_mode"],
        "recorded_evidence_level": raw_before_row.get("evidence_level"),
        "before_assignment_sha256": entry["before_assignment_sha256"],
    }

    return out, {
        "assignment_mode": entry["assignment_mode"],
        "unqualified_assignments": len(unqualified_pmids),
        "historical_grade_withheld": True,
    }
