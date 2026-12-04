"""Bind independent coverage verdicts to immutable claim/source identities.

This module does not decide clinical adequacy. The verifier supplies the state;
the server checks identity, verdict consistency and source membership.
"""

from copy import deepcopy
import hashlib
import json
from .evidence_need_routing import NEED_STATES

COVERAGE_PROMPT = (
    "For every verdict return requirement_state using the six need states. "
    "SUPPORTED requires independently supported content with bound source IDs; "
    "an intake SUPPORTED declaration or registry membership alone is not support. "
    "For other verdicts classify the actual unresolved requirement as "
    "PATIENT_FACT_MISSING, INTERNAL_ASSET_GAP, CLINICAL_EVIDENCE_GAP, "
    "CONFLICTING_SUPPORT or TECHNICAL_FAILURE. Missing patient facts are not "
    "literature gaps; missing media are asset gaps. Use existing reason_codes "
    "and source_ids; do not repeat explanations or perform retrieval. Return associated_need_ids "
    "from the supplied evidence_queries for the intake requirements this claim addresses. "
    "Use an empty list for unrelated claims. Supporting a disclosure translation does not "
    "supply the missing patient fact or asset described by that disclosure. "
    "For server-created source_localization disclosures, the verdict evaluates "
    "translation fidelity; requirement_state describes the unresolved information "
    "in that source. A faithful warning does not resolve the gap it warns about."
)


def coverage_schema(schema, need_ids=()):
    result = deepcopy(schema)
    item = result["properties"]["verdicts"]["items"]
    for branch in item.get("anyOf", [item]):
        branch["properties"]["requirement_state"] = {
            "type": "string",
            "enum": list(NEED_STATES),
        }
        branch["required"].append("requirement_state")
        ids = list(dict.fromkeys(need_ids))
        branch["properties"]["associated_need_ids"] = {
            "type": "array",
            "items": {"type": "string"},
        }
        if ids:
            branch["properties"]["associated_need_ids"]["items"]["enum"] = ids
        else:
            branch["properties"]["associated_need_ids"]["maxItems"] = 0
        branch["required"].append("associated_need_ids")
    return result


def validate_states(verdicts, *, claims=()):
    by_path = {claim.get("claim_path"): claim for claim in claims}
    for row in verdicts:
        state = row.get("requirement_state")
        if state not in NEED_STATES:
            return "Independent coverage state is missing or invalid."
        if (row.get("verdict") == "SUPPORTED") != (state == "SUPPORTED"):
            claim = by_path.get(row.get("claim_path"), {})
            source = claim.get("disclosure_source") or {}
            identifier = source.get("disclosure_id")
            # Translation support and the disclosed clinical gap are separate.
            # Only the server's reserved, exactly source-bound localization
            # claims get this distinction; a clinical leaf never does.
            if (
                row.get("verdict") == "SUPPORTED"
                and not claim.get("server_leaf")
                and identifier
                and claim.get("claim_path") == "statements.disclosure_" + identifier
                and claim.get("provenance") == {
                    "channel": "DERIVED_STRUCTURE",
                    "derivation_rule_id": "source_localization",
                }
                and set(row.get("source_ids") or []) == {identifier}
            ):
                continue
            return "Independent coverage state contradicts the verification verdict."
    return None


def _digest(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode()
    ).hexdigest()


def build_coverage(
    *,
    claims,
    verdicts,
    candidates,
    evidence,
    assessment,
    withheld_paths,
    language,
    media_bindings=(),
    delivered_paths=None,
    intake_needs=(),
    timeline_review=None,
):
    sources = {}
    # This is the server's existing approval dependency, not a model exemption.
    # Preserve the independent refusal; only draft creation can be deferred.
    timeline = timeline_review or {}
    timeline_paths = (
        set(timeline.get("paths") or ()) & set(timeline.get("reasons") or ())
        if timeline.get("state") == "AWAITING_DOCTOR" else set()
    )

    def register(identifier, record):
        if identifier:
            records = sources.setdefault(str(identifier), [])
            if record not in records:
                records.append(record)

    for fact in assessment.get("facts") or []:
        register(
            fact.get("fact_id"),
            {
                "kind": "patient_fact",
                "id": fact.get("fact_id"),
                "source_id": fact.get("source_id"),
            },
        )
        register(
            fact.get("source_id"),
            {"kind": "patient_source", "id": fact.get("source_id")},
        )
    for row in candidates:
        register(
            row.exercise_id,
            {
                "kind": "registry_exercise",
                "id": row.exercise_id,
                "version": row.registry_version,
                "content_sha256": row.registry_content_sha256,
            },
        )
    for row in evidence:
        register(
            row.pmid,
            {
                "kind": "evidence",
                "id": row.pmid,
                "source": row.source,
                "permission_receipt": list(
                    getattr(row, "permission_receipt", ()) or ()
                ),
            },
        )
    for claim in claims:
        disclosure = claim.get("disclosure_source") or {}
        register(
            disclosure.get("disclosure_id"),
            {"kind": "disclosure_source", "id": disclosure.get("disclosure_id")},
        )
    by_path = {}
    for verdict in verdicts:
        bucket = by_path.setdefault(str(verdict.get("claim_path") or ""), [])
        if verdict not in bucket:
            bucket.append(verdict)
    rows = []
    seen = set()
    for claim in claims:
        # Supporting prose remains inside the artifact. The coverage unit is
        # the server-owned clinical plan leaf, not an author's alias for it.
        if not claim.get("server_leaf"):
            continue
        path = str(claim.get("claim_path") or "")
        identity = _digest(
            {
                "path": path,
                "text": claim.get("text"),
                "provenance": claim.get("provenance"),
                "support": claim.get("support"),
            }
        )
        if identity in seen:
            continue
        seen.add(identity)
        matches = by_path.get(path, [])
        verdict = matches[0] if len(matches) == 1 else {}
        ids = list(dict.fromkeys(str(i) for i in verdict.get("source_ids") or []))
        invalid = [i for i in ids if len(sources.get(i, [])) != 1]
        state = verdict.get("requirement_state")
        error = validate_states([verdict])
        if invalid or error or (state == "SUPPORTED" and not ids):
            state = "TECHNICAL_FAILURE"
        rows.append(
            {
                "requirement_id": identity,
                "claim_path": path,
                "content_sha256": _digest(claim.get("text")),
                "state": state,
                "review_dependency": (
                    {"gate": "timeline_confirmation", "state": "AWAITING_DOCTOR"}
                    if path in timeline_paths
                    and state in {"PATIENT_FACT_MISSING", "CLINICAL_EVIDENCE_GAP"}
                    else None
                ),
                "delivered_path": (delivered_paths or {}).get(path),
                "content_scope": "independently_verified_claim_snapshot",
                "associated_need_ids": list(
                    dict.fromkeys(verdict.get("associated_need_ids") or [])
                ),
                "verdict": verdict.get("verdict"),
                "reason_codes": list(verdict.get("reason_codes") or []),
                "sources": [sources[i][0] for i in ids if len(sources.get(i, [])) == 1],
                "unbound_source_ids": invalid,
                "withheld": any(
                    path == p or path.startswith(p + ".") for p in withheld_paths
                ),
                "technical_reason": error
                or (
                    "unbound_or_missing_support"
                    if invalid or (state == "TECHNICAL_FAILURE" and not ids)
                    else None
                ),
            }
        )
    assets = [
        dict(
            binding,
            state=(
                "SUPPORTED"
                if binding.get("media_state") in {"BOUND", "NOT_REQUIRED"}
                else (
                    "INTERNAL_ASSET_GAP"
                    if binding.get("media_state") == "DOCTOR_MAY_ADD"
                    else "TECHNICAL_FAILURE"
                )
            ),
        )
        for binding in media_bindings
    ]
    needs = []
    for need in intake_needs:
        linked = [r for r in rows if need["query_id"] in r["associated_need_ids"]]
        supported = bool(linked) and all(r["state"] == "SUPPORTED" for r in linked)
        state = need["declared_state"]
        unresolved = {r["state"] for r in linked if r["state"] != "SUPPORTED"}
        if state not in {"SUPPORTED", "CLINICAL_EVIDENCE_GAP"}:
            # A supported disclosure does not supply the missing fact/asset.
            unresolved.add(state)
        elif not linked:
            unresolved.add("TECHNICAL_FAILURE" if state == "SUPPORTED" else state)
        # Preserve every independent gap type. A missing patient fact must not
        # become a technical/literature gap merely because the intake initially
        # expected this broad requirement to be supported. The representative
        # state prioritizes blocking workflow states; it is not a clinical score.
        ordered_states = [s for s in (
            "TECHNICAL_FAILURE", "CONFLICTING_SUPPORT", "CLINICAL_EVIDENCE_GAP",
            "PATIENT_FACT_MISSING", "INTERNAL_ASSET_GAP",
        ) if s in unresolved]
        state = ordered_states[0] if ordered_states else "SUPPORTED"
        blocking = [r["requirement_id"] for r in linked
                    if r["state"] in {"CLINICAL_EVIDENCE_GAP", "CONFLICTING_SUPPORT", "TECHNICAL_FAILURE"}
                    and not r["review_dependency"]]
        needs.append(
            dict(
                need,
                state=state,
                unresolved_states=ordered_states,
                independently_supported=(state == "SUPPORTED" and supported),
                linked_claims_supported=supported,
                generation_blocked=bool(blocking) or (
                    not linked and state in {"CLINICAL_EVIDENCE_GAP", "CONFLICTING_SUPPORT", "TECHNICAL_FAILURE"}
                ),
                generation_blocking_requirement_ids=blocking,
                review_deferred_requirement_ids=[r["requirement_id"] for r in linked if r["review_dependency"]],
                recommendation_ids=[r["requirement_id"] for r in linked],
            )
        )
    return {
        "contract": "recommendation-coverage/1",
        "language": language,
        "recommendations": rows,
        "asset_dependencies": assets,
        "intake_requirements": needs,
    }
