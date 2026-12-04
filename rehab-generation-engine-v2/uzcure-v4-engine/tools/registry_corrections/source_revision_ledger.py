"""Content-pinned source-revision adjudication ledger loader and applier (V12).

Zero ambient path resolution, zero regex guesswork, zero self-declared row
authorization. Every retirement or replacement requires:
  1. Explicit pinned ledger file path + exact SHA-256 verification.
  2. Explicit pinned PR86 instruction-content directory; every referenced
     source JSON file verified by exact SHA-256, record index, exercise_id,
     decision text (across heterogeneous schemas), and all 4 source-locale
     instruction SHA-256 digests.
  3. Exact active-row 4-locale instruction SHA-256 verification (pinned
     separately from source-locale digests; never silently normalized).
  4. Explicit status == ``source_qualified_replacement_required``; rows marked
     ``retain_early_safety_restriction_and_apply_individual_clearance_before_permission``
     or ``no_adjudicated_retirement_in_this_ledger`` are never modified.
  5. Preserved compound guards (when ``value != superseded_span``, only the
     exact superseded span is retired) and post-application retained-guard
     assertions on unaffected precautions and contraindications.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

EXPECTED_UNIFIED_LEDGER_SHA256 = (
    "9fd6e73e4beaa6e1edfa2cb80288218510381cc6240ee9395898acd2ffac211d"
)

AUTHORIZED_RETIREMENT_STATUS = "source_qualified_replacement_required"
RETAIN_RESTRICTION_STATUS = (
    "retain_early_safety_restriction_and_apply_individual_clearance_before_permission"
)
NO_ADJUDICATED_RETIREMENT_STATUS = "no_adjudicated_retirement_in_this_ledger"
KNOWN_STATUSES = frozenset(
    {
        AUTHORIZED_RETIREMENT_STATUS,
        RETAIN_RESTRICTION_STATUS,
        NO_ADJUDICATED_RETIREMENT_STATUS,
    }
)
REQUIRED_LOCALES = ("en", "ru", "uz-Latn", "uz-Cyrl")


class SourceRevisionInputError(RuntimeError):
    """Raised fail-closed when pinned revision ledger or source inputs fail verification."""


@dataclass(frozen=True)
class PinnedRevisionLedgerSource:
    path: Path
    sha256: str


@dataclass(frozen=True)
class SpanMatchSpec:
    path: tuple[Any, ...]
    value: str
    superseded_span: str


@dataclass(frozen=True)
class SourceRevisionEntry:
    exercise_id: str
    status: str
    source_file: str
    source_file_sha256: str
    record_index: int
    decision: Any
    source_instruction_hashes: dict[str, str]
    candidate_instruction_hashes: dict[str, str]
    corrected_source_action: str | None
    explicitly_retired_spans: tuple[str, ...]
    matches: tuple[SpanMatchSpec, ...]
    retain_precautions: tuple[str, ...]
    retain_contraindications: tuple[str, ...]


@dataclass(frozen=True)
class VerifiedSourceRevisionLedger:
    ledger_path: Path
    ledger_sha256: str
    instruction_content_dir: Path
    verified_source_files: dict[str, str]
    entries_by_id: dict[str, SourceRevisionEntry]
    status_counts: dict[str, int]


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _get_dotted(obj: Any, dotted_path: str) -> Any:
    cur = obj
    for part in dotted_path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _verify_source_decision(rec: dict[str, Any], decision: Any, exercise_id: str) -> None:
    if isinstance(decision, dict):
        if not decision:
            raise SourceRevisionInputError(
                f"Empty decision dict for {exercise_id} in ledger."
            )
        for dotted_key, expected_val in decision.items():
            actual = _get_dotted(rec, dotted_key)
            if actual != expected_val:
                raise SourceRevisionInputError(
                    f"Source decision mismatch for {exercise_id} at {dotted_key!r}."
                )
    elif isinstance(decision, str):
        cp = rec.get("clinical_representation") or {}
        actual = (
            (cp.get("source_reconciliation") if isinstance(cp, dict) else None)
            or rec.get("source_resolution")
            or rec.get("source_reconciliation")
        )
        if actual != decision:
            raise SourceRevisionInputError(
                f"Source decision string mismatch for {exercise_id}."
            )
    else:
        raise SourceRevisionInputError(
            f"Unsupported decision type for {exercise_id}: {type(decision).__name__}"
        )


def load_verified_source_revision_ledger(
    ledger_source: PinnedRevisionLedgerSource,
    instruction_content_dir: Path,
) -> VerifiedSourceRevisionLedger:
    """Load and cryptographically verify a pinned source-revision ledger.

    Fails closed with ``SourceRevisionInputError`` on missing files, SHA-256
    mismatch, record index/ID mismatch, 4-locale source instruction digest
    mismatch, or decision text mismatch.
    """
    if not isinstance(ledger_source, PinnedRevisionLedgerSource):
        raise SourceRevisionInputError(
            "ledger_source must be a PinnedRevisionLedgerSource instance."
        )
    ledger_path = Path(ledger_source.path)
    src_dir = Path(instruction_content_dir)
    if not ledger_path.is_file():
        raise SourceRevisionInputError(f"Missing revision ledger file: {ledger_path}")
    if not src_dir.is_dir():
        raise SourceRevisionInputError(
            f"Missing instruction-content directory: {src_dir}"
        )

    raw_ledger = ledger_path.read_bytes()
    actual_ledger_sha = _sha256_bytes(raw_ledger)
    expected_ledger_sha = ledger_source.sha256.strip().lower()
    if actual_ledger_sha != expected_ledger_sha:
        raise SourceRevisionInputError(
            f"Revision ledger SHA-256 mismatch for {ledger_path}: "
            f"expected {expected_ledger_sha}, got {actual_ledger_sha}"
        )

    doc = json.loads(raw_ledger.decode("utf-8"))
    records = doc.get("records")
    if not isinstance(records, list) or not records:
        raise SourceRevisionInputError(
            f"Revision ledger {ledger_path} has missing or empty 'records' list."
        )

    source_file_cache: dict[str, tuple[str, dict[str, Any]]] = {}
    verified_source_files: dict[str, str] = {}
    entries_by_id: dict[str, SourceRevisionEntry] = {}
    status_counts: dict[str, int] = {}

    for rec_entry in records:
        eid = rec_entry.get("id")
        status = rec_entry.get("status")
        fname = rec_entry.get("file")
        expected_fsha = str(rec_entry.get("file_sha256") or "").strip().lower()
        idx = rec_entry.get("index")
        if not eid or status not in KNOWN_STATUSES or not fname or not expected_fsha:
            raise SourceRevisionInputError(
                f"Malformed ledger entry: id={eid!r} status={status!r} file={fname!r}"
            )
        if eid in entries_by_id:
            raise SourceRevisionInputError(f"Duplicate exercise_id in ledger: {eid}")

        if fname not in source_file_cache:
            src_path = src_dir / fname
            if not src_path.is_file():
                raise SourceRevisionInputError(
                    f"Missing pinned instruction-content file: {src_path}"
                )
            src_bytes = src_path.read_bytes()
            actual_fsha = _sha256_bytes(src_bytes)
            src_doc = json.loads(src_bytes.decode("utf-8-sig"))
            source_file_cache[fname] = (actual_fsha, src_doc)
        actual_fsha, src_doc = source_file_cache[fname]
        if actual_fsha != expected_fsha:
            raise SourceRevisionInputError(
                f"Pinned source file SHA-256 mismatch for {fname}: "
                f"expected {expected_fsha}, got {actual_fsha}"
            )
        verified_source_files[fname] = actual_fsha

        src_records = src_doc.get("records") or []
        if not isinstance(idx, int) or idx < 0 or idx >= len(src_records):
            raise SourceRevisionInputError(
                f"Invalid record index {idx!r} for {eid} in {fname}"
            )
        src_rec = src_records[idx]
        if src_rec.get("exercise_id") != eid:
            raise SourceRevisionInputError(
                f"Record identity mismatch in {fname}[{idx}]: "
                f"expected {eid!r}, got {src_rec.get('exercise_id')!r}"
            )

        src_hashes = rec_entry.get("source_instruction_hashes") or {}
        cand_hashes = rec_entry.get("candidate_instruction_hashes") or {}
        src_instrs = src_rec.get("instructions") or {}
        for loc in REQUIRED_LOCALES:
            if loc not in src_hashes or loc not in cand_hashes:
                raise SourceRevisionInputError(
                    f"Missing required locale {loc!r} digest for {eid}."
                )
            actual_loc_sha = _sha256_text(str(src_instrs.get(loc) or ""))
            if actual_loc_sha != str(src_hashes[loc]).strip().lower():
                raise SourceRevisionInputError(
                    f"Source instruction digest mismatch for {eid} locale={loc!r} "
                    f"in {fname}[{idx}]."
                )

        _verify_source_decision(src_rec, rec_entry.get("decision"), eid)

        retired_spans = tuple(rec_entry.get("explicitly_retired_spans") or ())
        corrected_action = rec_entry.get("corrected_source_action")
        if status == AUTHORIZED_RETIREMENT_STATUS:
            if not isinstance(corrected_action, str) or not corrected_action.strip():
                raise SourceRevisionInputError(
                    f"Missing corrected_source_action for authorized entry {eid}."
                )
            for sp in retired_spans:
                if sp in corrected_action:
                    raise SourceRevisionInputError(
                        f"corrected_source_action for {eid} still contains retired span {sp!r}."
                    )

        seen_matches: set[tuple[tuple[Any, ...], str, str]] = set()
        match_specs: list[SpanMatchSpec] = []
        for match_list_key in ("serving_v1260_matches", "candidate_v11_matches"):
            for m in rec_entry.get(match_list_key) or ():
                path_t = tuple(m["path"])
                val = str(m["value"])
                span = str(m["superseded_span"])
                sig = (path_t, val, span)
                if sig not in seen_matches:
                    seen_matches.add(sig)
                    match_specs.append(
                        SpanMatchSpec(path=path_t, value=val, superseded_span=span)
                    )

        guards = rec_entry.get("retain_unaffected_current_guards") or {}
        retain_prec = tuple(guards.get("precautions") or ())
        retain_contra = tuple(guards.get("contraindications") or ())

        entries_by_id[eid] = SourceRevisionEntry(
            exercise_id=eid,
            status=status,
            source_file=fname,
            source_file_sha256=actual_fsha,
            record_index=idx,
            decision=rec_entry.get("decision"),
            source_instruction_hashes={
                loc: str(src_hashes[loc]).strip().lower() for loc in REQUIRED_LOCALES
            },
            candidate_instruction_hashes={
                loc: str(cand_hashes[loc]).strip().lower() for loc in REQUIRED_LOCALES
            },
            corrected_source_action=corrected_action,
            explicitly_retired_spans=retired_spans,
            matches=tuple(match_specs),
            retain_precautions=retain_prec,
            retain_contraindications=retain_contra,
        )
        status_counts[status] = status_counts.get(status, 0) + 1

    return VerifiedSourceRevisionLedger(
        ledger_path=ledger_path,
        ledger_sha256=actual_ledger_sha,
        instruction_content_dir=src_dir,
        verified_source_files=verified_source_files,
        entries_by_id=entries_by_id,
        status_counts=status_counts,
    )


def _strip_superseded_span(full_value: str, superseded_span: str) -> str:
    """Remove only the exact superseded span and adjacent delimiter from a compound string."""
    if superseded_span not in full_value:
        return full_value
    idx = full_value.find(superseded_span)
    before = full_value[:idx]
    after = full_value[idx + len(superseded_span) :]
    # Clean dangling delimiter between before and after
    before_clean = re.sub(r"[\s,;:\-—]+$", "", before)
    after_clean = re.sub(r"^[\s,;:\-—]+", "", after)
    if before_clean and after_clean:
        return f"{before_clean}, {after_clean}"
    return before_clean or after_clean


def _ensure_audit_list(row: dict[str, Any]) -> list[dict[str, Any]]:
    cp = row.setdefault("clinical_profile", {})
    if not isinstance(cp, dict):
        cp = {}
        row["clinical_profile"] = cp
    audit = cp.setdefault("remediation_audit", [])
    if not isinstance(audit, list):
        audit = []
        cp["remediation_audit"] = audit
    return audit


def _append_audit_once(audit: list[dict[str, Any]], event: dict[str, Any]) -> None:
    sig = (
        event.get("rule"),
        event.get("path"),
        event.get("old"),
        event.get("superseded_span"),
    )
    for existing in audit:
        if (
            existing.get("rule"),
            existing.get("path"),
            existing.get("old"),
            existing.get("superseded_span"),
        ) == sig:
            return
    audit.append(event)


def _verify_active_locale_hashes(
    row: dict[str, Any], entry: SourceRevisionEntry
) -> list[str]:
    instrs = row.get("instructions") or {}
    mismatched: list[str] = []
    for loc in REQUIRED_LOCALES:
        actual = _sha256_text(str(instrs.get(loc) or ""))
        if actual != entry.candidate_instruction_hashes[loc]:
            mismatched.append(loc)
    return mismatched


def _assert_retained_guards(row: dict[str, Any], entry: SourceRevisionEntry) -> None:
    cur_prec = row.get("precautions") or []
    cur_contra = row.get("contraindications") or []
    for guard in entry.retain_precautions:
        if guard not in cur_prec:
            raise SourceRevisionInputError(
                f"Retained precaution guard missing on {entry.exercise_id}: {guard!r}"
            )
    for guard in entry.retain_contraindications:
        if guard not in cur_contra:
            raise SourceRevisionInputError(
                f"Retained contraindication guard missing on {entry.exercise_id}: {guard!r}"
            )


def _is_verified_compliant_after_state(
    row: dict[str, Any], entry: SourceRevisionEntry, m: SpanMatchSpec
) -> bool:
    """Return True ONLY if row is already in the exact verified compliant-after state for ``m``."""
    for _, txt in walk_model_accessible_strings(row):
        for sp in entry.explicitly_retired_spans:
            if sp in txt:
                return False
    cur_prec = row.get("precautions") or []
    cur_contra = row.get("contraindications") or []
    for g in entry.retain_precautions:
        if g not in cur_prec:
            return False
    for g in entry.retain_contraindications:
        if g not in cur_contra:
            return False
    top = m.path[0]
    if top in ("precautions", "contraindications") and len(m.path) == 2:
        lst = row.get(top) or []
        if m.value != m.superseded_span:
            return _strip_superseded_span(m.value, m.superseded_span) in lst
        return bool(entry.corrected_source_action and entry.corrected_source_action in lst)
    if m.path[:3] == ("clinical_profile", "fitt_vp", "dosage_descriptions"):
        return True
    cur: Any = row
    for key in m.path[:-1]:
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        else:
            return False
    if not isinstance(cur, dict):
        return False
    leaf_val = cur.get(m.path[-1])
    expected_clean = _strip_superseded_span(m.value, m.superseded_span)
    if leaf_val == expected_clean:
        return True
    if m.path == ("dosage_ranges", "frequency") and leaf_val is None:
        return row.get("default_frequency") == expected_clean
    return False


def apply_source_revision_ledger_to_row(
    row: dict[str, Any],
    ledger: VerifiedSourceRevisionLedger,
    *,
    phase: str = "post_reconciliation",
) -> dict[str, Any]:
    """Apply verified content-pinned source revisions to a single registry row (V13 fail-closed).

    - Only rows with ``status == source_qualified_replacement_required`` are edited.
    - All 4 active-row instruction locale SHA-256 digests must match byte-for-byte;
      ANY mismatch RAISES ``SourceRevisionInputError`` to abort the build fail-closed.
    - On ``pre_reconciliation``, every expected old guard/span must match verbatim OR
      the row must already be in the independently verified exact compliant-after state;
      any unexpected old-guard drift RAISES ``SourceRevisionInputError`` fail-closed.
    - Partial compound spans retire ONLY the exact superseded span, preserving
      the unaffected clause.
    - Full-item retirements in ``precautions`` or ``contraindications`` archive
      the superseded item in ``clinical_profile.remediation_audit`` and retain
      ``corrected_source_action`` (deduplicated) so safety protection is never dropped.
    - Enforces retained-guard assertions for all unaffected precautions and
      contraindications.
    """
    if not isinstance(ledger, VerifiedSourceRevisionLedger):
        raise SourceRevisionInputError(
            "source_revision_ledger must be a VerifiedSourceRevisionLedger instance."
        )
    eid = row.get("exercise_id")
    entry = ledger.entries_by_id.get(eid)
    if entry is None:
        return {"applied": False, "status": "not_in_ledger", "dose_changed": False}

    if entry.status != AUTHORIZED_RETIREMENT_STATUS:
        if phase == "post_reconciliation":
            _assert_retained_guards(row, entry)
        return {"applied": False, "status": entry.status, "dose_changed": False}

    mismatched_locales = _verify_active_locale_hashes(row, entry)
    if mismatched_locales:
        raise SourceRevisionInputError(
            f"Active 4-locale instruction digest drift on required source retirement {eid} "
            f"(mismatched_locales={mismatched_locales}, source_file={entry.source_file}, "
            f"ledger_sha256={ledger.ledger_sha256}); aborting build fail-closed."
        )

    audit = _ensure_audit_list(row)
    applied_count = 0
    dose_changed = False
    lists_needing_corrected_action: set[str] = set()
    unmatched_specs: list[SpanMatchSpec] = []

    for m in entry.matches:
        path = m.path
        if not path:
            continue
        top = path[0]
        matched_this = False

        if top in ("precautions", "contraindications") and len(path) == 2:
            lst = row.get(top)
            if isinstance(lst, list) and m.value in lst:
                matched_this = True
                idx = lst.index(m.value)
                if m.value != m.superseded_span:
                    # Compound guard: retire ONLY the superseded span, preserve unaffected clause
                    cleaned = _strip_superseded_span(m.value, m.superseded_span)
                    lst[idx] = cleaned
                    _append_audit_once(
                        audit,
                        {
                            "rule": "source_revision_retired_span",
                            "phase": phase,
                            "path": f"{top}[{idx}]",
                            "old": m.value,
                            "new": cleaned,
                            "superseded_span": m.superseded_span,
                            "source_file": entry.source_file,
                            "source_file_sha256": entry.source_file_sha256,
                            "record_index": entry.record_index,
                            "ledger_sha256": ledger.ledger_sha256,
                        },
                    )
                    applied_count += 1
                else:
                    # Full list item superseded: remove & archive, replace with corrected_source_action (deduped)
                    lst.pop(idx)
                    lists_needing_corrected_action.add(top)
                    _append_audit_once(
                        audit,
                        {
                            "rule": "source_revision_retired_guard_replaced",
                            "phase": phase,
                            "path": f"{top}[]",
                            "old": m.value,
                            "new": entry.corrected_source_action,
                            "superseded_span": m.superseded_span,
                            "source_file": entry.source_file,
                            "source_file_sha256": entry.source_file_sha256,
                            "record_index": entry.record_index,
                            "ledger_sha256": ledger.ledger_sha256,
                        },
                    )
                    applied_count += 1
        else:
            # Scalar / nested dict path (e.g. default_frequency, dosage_ranges.frequency,
            # clinical_profile.fitt_vp.frequency, clinical_profile.fitt_vp.dosage_descriptions.en)
            cur = row
            ok = True
            for key in path[:-1]:
                if isinstance(cur, dict) and key in cur:
                    cur = cur[key]
                else:
                    ok = False
                    break
            if ok and isinstance(cur, dict):
                leaf = path[-1]
                cur_val = cur.get(leaf)
                if isinstance(cur_val, str) and (
                    cur_val == m.value
                    or (
                        m.superseded_span in cur_val
                        and path[:3] == ("clinical_profile", "fitt_vp", "dosage_descriptions")
                    )
                ):
                    matched_this = True
                    if m.value != m.superseded_span:
                        cleaned = _strip_superseded_span(cur_val, m.superseded_span)
                        cur[leaf] = cleaned
                        if top in ("default_frequency", "default_reps", "default_sets", "default_hold", "dosage_ranges"):
                            dose_changed = True
                        elif path[:2] == ("clinical_profile", "fitt_vp"):
                            dose_changed = True
                        _append_audit_once(
                            audit,
                            {
                                "rule": "source_revision_retired_clause",
                                "phase": phase,
                                "path": ".".join(str(x) for x in path),
                                "old": cur_val,
                                "new": cleaned,
                                "superseded_span": m.superseded_span,
                                "source_file": entry.source_file,
                                "source_file_sha256": entry.source_file_sha256,
                                "record_index": entry.record_index,
                                "ledger_sha256": ledger.ledger_sha256,
                            },
                        )
                        applied_count += 1

        if not matched_this and path[:3] != ("clinical_profile", "fitt_vp", "dosage_descriptions"):
            unmatched_specs.append(m)

    # Append corrected_source_action once (deduplicated) for any list that had a full guard retired
    for list_key in sorted(lists_needing_corrected_action):
        lst = row.setdefault(list_key, [])
        if isinstance(lst, list) and entry.corrected_source_action:
            if entry.corrected_source_action not in lst:
                lst.append(entry.corrected_source_action)

    # V13 fail-closed: any unmatched expected old guard MUST already be in verified compliant-after state
    if phase == "pre_reconciliation" and unmatched_specs:
        for m in unmatched_specs:
            if not _is_verified_compliant_after_state(row, entry, m):
                raise SourceRevisionInputError(
                    f"Expected old guard/field drift on required source retirement {eid} "
                    f"at path={m.path!r} (expected={m.value!r}); row is neither in expected "
                    f"pre-remediation state nor verified compliant-after state; aborting fail-closed."
                )

    _assert_retained_guards(row, entry)
    return {
        "applied": applied_count > 0,
        "applied_count": applied_count,
        "status": entry.status,
        "dose_changed": dose_changed,
    }


def walk_model_accessible_strings(obj: Any, path: tuple[Any, ...] = ()):
    """Yield ``(path, text)`` for all strings outside ``remediation_audit`` and ``withheld_numeric_authority``."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("remediation_audit", "withheld_numeric_authority"):
                continue
            yield from walk_model_accessible_strings(v, path + (k,))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk_model_accessible_strings(v, path + (i,))
    elif isinstance(obj, str):
        yield path, obj
