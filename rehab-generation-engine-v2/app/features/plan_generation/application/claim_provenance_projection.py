"""Public evidence rows derived only from retained, independently checked content.

No clinical prose is generated here. Paths refer to the delivered plan, while
verification and source bindings continue to refer to the authored artifact.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from copy import deepcopy
from typing import Any

from app.features.plan_generation.domain.entities import ClaimProvenance
from app.features.plan_generation.domain.findings import safety_alert_ids

_MISSING = object()


def _value(plan: Any, path: str) -> Any:
    value = plan
    for part in path.split("."):
        if isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        elif isinstance(value, dict) and part in value:
            value = value[part]
        else:
            return _MISSING
    return value


def removed_plan_units(plan: Any, removed: Iterable[str]) -> set[str]:
    """Keep deletion and provenance indices consistent for dependent fields.

    A dose/schedule cannot outlive a refused medicine identity. This describes
    the schema relationship, not any drug name or clinical classification.
    """
    from app.features.plan_generation.domain.plan_rows import removed_units

    return removed_units(removed, plan if isinstance(plan, dict) else {})


def _typed_source_rows(value: Any) -> list[Mapping[str, Any]]:
    """The objects of one leaf value that declare typed sources (patient_fact_ids / evidence_ids)."""
    rows = value if isinstance(value, list) else [value]
    return [row for row in rows if isinstance(row, Mapping) and ("patient_fact_ids" in row or "evidence_ids" in row)]


def _delivered_paths(plan: Any, removed: set[str]) -> dict[str, str]:
    removed = removed_plan_units(plan, removed)
    paths: dict[str, str] = {}

    def walk(value: Any, old: str, new: str) -> None:
        if old in removed:
            return
        paths[old] = new
        if isinstance(value, dict):
            for key, child in value.items():
                walk(child, f"{old}.{key}" if old else key, f"{new}.{key}" if new else key)
        elif isinstance(value, list):
            next_index = 0
            for index, child in enumerate(value):
                old_child = f"{old}.{index}"
                if old_child not in removed:
                    walk(child, old_child, f"{new}.{next_index}")
                    next_index += 1

    walk(plan, "", "")
    return paths


def project_claim_provenance(
    *,
    authored_plan: Mapping[str, Any],
    delivered_plan: Mapping[str, Any],
    content_withheld_paths: Iterable[str],
    statements: Sequence[Mapping[str, Any]],
    verdicts: Sequence[Mapping[str, Any]],
    evidence_pack: Sequence[Mapping[str, Any]],
    patient_fact_ids: Iterable[str] = (),
    clinician_fact_ids: Iterable[str] = (),
) -> list[dict[str, Any]]:
    """Project non-exercise leaves without promoting membership into support.

    Caller supplies the final verified plan BEFORE pruning, the final delivered
    body and the exact deletion set used by prune_plan (not all refusals).
    Ambiguous verdicts, changed content and unbound citations are omitted.
    Applicability and conflict follow from the SUPPORTED verdict (see below);
    no stage assesses source currency, so freshness remains unknown.
    """
    from app.features.plan_generation.infrastructure.drug_label_source import is_label_evidence_id

    paths = _delivered_paths(authored_plan, set(content_withheld_paths))
    by_path: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    claims: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in verdicts:
        by_path[str(row.get("claim_path") or "")].append(row)
    for row in statements:
        if row.get("server_leaf") is True:
            claims[str(row.get("claim_path") or "")].append(row)
    pmids = {
        str(row.get("pmid"))
        for row in evidence_pack
        if re.fullmatch(r"\d{1,12}", str(row.get("pmid") or ""))
        # A regulatory label section (SPEC-SOURCES): cited by set id and version.
        or is_label_evidence_id(str(row.get("pmid") or ""))
    }
    patient_ids, clinician_ids = set(patient_fact_ids), set(clinician_fact_ids)
    result = []
    for old_path, rows in claims.items():
        checks = by_path.get(old_path, [])
        if len(rows) != 1 or len(checks) != 1 or checks[0].get("verdict") != "SUPPORTED":
            continue
        # Exercise identity and registry bindings have their own public sidecar.
        if "exercises" in old_path.split("."):
            continue
        new_path = paths.get(old_path)
        if not new_path:
            continue
        before, after = _value(authored_plan, old_path), _value(delivered_plan, new_path)
        if (
            before is _MISSING
            or after is _MISSING
            or before != after
            or after in (None, "", [], {})
        ):
            continue
        question = str(rows[0].get("text") or "")
        prefixes = ("Plan leaf as authored: ", "Plan leaf after bounded repair: ")
        prefix = next((item for item in prefixes if question.startswith(item)), None)
        if prefix is None:
            continue
        try:
            bound_value = json.loads(question[len(prefix) :])
        except (ValueError, TypeError):
            continue
        from app.features.plan_generation.domain.plan_rows import without_row_identity

        if bound_value != without_row_identity(before):
            continue
        cited = {str(item) for item in checks[0].get("source_ids", [])}
        bound_pmids: set[str] = set()
        bound_facts: list[str] = []
        for support in rows[0].get("support", []):
            if not isinstance(support, dict) or support.get("support_state") != "SUPPORTED":
                continue
            provenance = support.get("provenance") or {}
            channel = provenance.get("channel")
            if channel == "GENERAL_EVIDENCE":
                pmid = str(provenance.get("pmid") or provenance.get("evidence_id") or "")
                if pmid in pmids and pmid in cited:
                    bound_pmids.add(pmid)
            elif channel == "PATIENT_FACT":
                fact_id = str(provenance.get("patient_fact_id") or "")
                if fact_id in patient_ids and fact_id in cited:
                    bound_facts.append(fact_id)
            elif channel == "CLINICIAN_FACT":
                fact_id = str(provenance.get("clinician_fact_id") or "")
                if fact_id in clinician_ids and fact_id in cited:
                    bound_facts.append(fact_id)
        # A TYPED LEAF NAMES ITS OWN SOURCES (R1i). A statement carries one
        # provenance, so an interaction claim could bind its label OR one
        # medicine, never both: on staging every interaction had
        # patient_fact_ids=[] although the verifier cited both medicines' facts
        # (hip 092c21f0). A drug interaction row states the facts of the
        # medicines it concerns and the passages that state it; each is bound
        # only where the independent verifier cited it too.
        for typed in _typed_source_rows(before):
            for fact_id in typed.get("patient_fact_ids") or []:
                if str(fact_id) in patient_ids and str(fact_id) in cited:
                    bound_facts.append(str(fact_id))
            for evidence_id in typed.get("evidence_ids") or []:
                if str(evidence_id) in pmids and str(evidence_id) in cited:
                    bound_pmids.add(str(evidence_id))
        has_context = bool(bound_facts)
        if not bound_pmids and not has_context:
            continue
        grounding = (
            "patient_context_and_evidence"
            if bound_pmids and has_context
            else "external_evidence"
            if bound_pmids
            else "patient_context"
        )
        # Exact leaf bytes/values, not the author's paraphrase or server prompt.
        text = (
            after
            if isinstance(after, str)
            else json.dumps(after, ensure_ascii=False, sort_keys=True)
        )
        result.append(
            ClaimProvenance(
                claim_path=new_path,
                claim_text=text,
                grounding_source=grounding,
                evidence_pmids=sorted(bound_pmids),
                patient_fact_ids=list(dict.fromkeys(bound_facts)),
                # DERIVED FROM THE VERDICT, NOT WRITTEN AS CONSTANTS (LM-15).
                # Only a SUPPORTED verdict reaches this row, and the verifier
                # judges population and phase applicability and conflicting
                # evidence for every claim, answering NOT_APPLICABLE or
                # CONTRADICTED instead (VERIFY_COMPLETE_ARTIFACT_PROMPT
                # "Verify:"). So SUPPORTED is "applicable", and "no conflict"
                # wherever a cited passage was adjudicated. Nothing checks a
                # source's currency, so freshness stays honestly unknown.
                applicability="applicable",
                conflict_status="clear" if bound_pmids else "unchecked",
                freshness_status="unknown",
            ).model_dump(mode="json")
        )
    return result


def clinical_claim_value(plan: Any, path: str) -> Any:
    """Compare safety content independently of its server-derived display ID.

    The API annotates only top-level safety alert rows. Do not recursively drop
    keys named finding_id: elsewhere they may be clinically meaningful. Even
    here ignore only the exact value derived by the server's annotator.
    """
    value = _value(plan, path)
    # The ids the server's annotator gives this list, by position: identical
    # rows are numbered (C8-8), so a row's id depends on its place among them.
    server_ids = safety_alert_ids(_value(plan, "safety_alerts"))

    def safety_row(row: Any, index: int) -> Any:
        expected = server_ids[index] if 0 <= index < len(server_ids) else None
        if isinstance(row, dict) and expected is not None and row.get("finding_id") == expected:
            return {key: item for key, item in row.items() if key != "finding_id"}
        return row

    if path == "safety_alerts" and isinstance(value, list):
        return [safety_row(row, index) for index, row in enumerate(value)]
    match = re.fullmatch(r"safety_alerts\.(\d+)", path)
    if match:
        return safety_row(value, int(match.group(1)))
    return value


def preserve_unchanged_claim_provenance(
    stored: Mapping[str, Any],
    edited: dict[str, Any],
) -> None:
    """Ignore client evidence rows; retain server rows only for unchanged units.

    A changed/reordered list invalidates all evidence beneath that list. This
    deliberately avoids guessing identity from duplicated clinical sentences.
    """
    kept = []
    rows = stored.get("claim_provenance", [])
    path_counts: dict[str, int] = defaultdict(int)
    for row in rows:
        if isinstance(row, dict):
            path_counts[str(row.get("claim_path") or "")] += 1
    for row in rows:
        if not isinstance(row, dict):
            continue
        path = str(row.get("claim_path") or "")
        if path_counts[path] != 1:
            continue
        before, after = clinical_claim_value(stored, path), clinical_claim_value(edited, path)
        if before is _MISSING or after is _MISSING or before != after:
            continue
        exact_text = (
            before
            if isinstance(before, str)
            else json.dumps(before, ensure_ascii=False, sort_keys=True)
        )
        if row.get("claim_text") != exact_text:
            continue
        parts = path.split(".")
        list_changed = any(
            isinstance(clinical_claim_value(stored, ".".join(parts[:index])), list)
            and clinical_claim_value(stored, ".".join(parts[:index]))
            != clinical_claim_value(edited, ".".join(parts[:index]))
            for index in range(1, len(parts))
        )
        if not list_changed:
            kept.append(deepcopy(row))
    edited["claim_provenance"] = kept
