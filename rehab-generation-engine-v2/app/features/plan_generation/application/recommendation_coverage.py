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
    "PATIENT_FACT_MISSING, INTERNAL_ASSET_GAP, CLINICAL_EVIDENCE_GAP or "
    "CONFLICTING_SUPPORT. Missing patient facts are not "
    "literature gaps; missing media are asset gaps. Use existing reason_codes "
    "and source_ids; do not repeat explanations or perform retrieval. Return associated_need_ids "
    "from the supplied evidence_queries for the intake requirements this claim addresses. "
    "Use an empty list for unrelated claims. Supporting a disclosure translation does not "
    "supply the missing patient fact or asset described by that disclosure. "
    "For server-created source_localization disclosures, the verdict evaluates "
    "translation fidelity; requirement_state describes the unresolved information "
    "in that source. A faithful warning does not resolve the gap it warns about."
)


# WHAT THE VERIFIER CAN OBSERVE. TECHNICAL_FAILURE names a failure of this
# system (unbound or missing support, an invalid row), which only the server
# can see; `build_coverage` assigns it. Offered to Call 3 it was a way for a
# model to block a verified plan as "technical" (0 of 1,275 live verifier rows
# used it, staging 2026-10-04 corpus), so it is not on the verifier's wire.
VERIFIER_NEED_STATES = tuple(state for state in NEED_STATES if state != "TECHNICAL_FAILURE")


def coverage_schema(schema, need_ids=()):
    result = deepcopy(schema)
    item = result["properties"]["verdicts"]["items"]
    for branch in item.get("anyOf", [item]):
        branch["properties"]["requirement_state"] = {
            "type": "string",
            "enum": list(VERIFIER_NEED_STATES),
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


def wire_coverage_schema(schema):
    """The coverage fields in the one shape every job sends (S8): the state enum, and
    need ids as strings. The run's ids are in the input and the server grades against
    coverage_schema(schema, need_ids)."""
    result = coverage_schema(schema, ("_",))
    item = result["properties"]["verdicts"]["items"]
    for branch in item.get("anyOf", [item]):
        branch["properties"]["associated_need_ids"] = {"type": "array", "items": {"type": "string"}}
    # THE COUPLING THE SERVER GRADES IS STATED ON THE WIRE (staging 2026-10-12: 8/8 generations
    # stopped at VERIFY, "coverage state contradicts the verification verdict"). validate_states
    # requires verdict SUPPORTED <=> requirement_state SUPPORTED, except a server localization
    # disclosure (its verdict judges translation fidelity; its state the gap the warning names).
    # The per-batch verifier_source_contract carried this, but since S8 it is no longer sent, so it
    # lived only in prompt prose. Three job-independent branches keep S8's one-schema cache key.
    if "anyOf" in item:
        raise ValueError("wire_coverage_schema expects one verdict row shape")
    gaps = [state for state in VERIFIER_NEED_STATES if state != "SUPPORTED"]
    refusals = [v for v in item["properties"]["verdict"]["enum"] if v != "SUPPORTED"]

    def _row(verdicts, states, claim_path=None, min_sources=None, max_sources=None):
        row = deepcopy(item)
        row["properties"]["verdict"] = {**row["properties"]["verdict"], "enum": list(verdicts)}
        row["properties"]["requirement_state"] = {**row["properties"]["requirement_state"], "enum": list(states)}
        if claim_path is not None:
            row["properties"]["claim_path"] = {**row["properties"]["claim_path"], "pattern": claim_path}
        sources = dict(row["properties"]["source_ids"])
        if min_sources is not None:
            sources["minItems"] = min_sources
        if max_sources is not None:
            sources["maxItems"] = max_sources
        row["properties"]["source_ids"] = sources
        return row

    # Every rule of the per-batch contract that names no job identity (verifier_source_contract): a
    # supported clinical claim rests on at least one cited source (build_coverage marks a SUPPORTED leaf
    # without one TECHNICAL_FAILURE; staging 550f427, 4/4 jobs); a server localization disclosure cites
    # nothing (its one source is bound by the server, bind_localization_sources) and its state is the gap
    # its warning names; a refusal classifies its gap and may cite nothing. Which ids may be cited is the
    # job's identity, judged after the answer (membership gate), never enumerated here (S8).
    result["properties"]["verdicts"]["items"] = {"anyOf": [
        _row(["SUPPORTED"], ["SUPPORTED"], min_sources=1),
        _row(["SUPPORTED"], list(VERIFIER_NEED_STATES), claim_path=r"^statements\.disclosure_", max_sources=0),
        _row(refusals, gaps),
    ]}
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
    drafted_paths=(),
):
    sources = {}
    # This is the server's existing approval dependency, not a model exemption.
    # Preserve the independent refusal; only draft creation can be deferred.
    timeline = timeline_review or {}
    timeline_paths = (
        set(timeline.get("paths") or ()) & set(timeline.get("reasons") or ())
        if timeline.get("state") == "AWAITING_DOCTOR" else set()
    )
    # F11-7: what the pipeline delivered under a doctor gate (an exercise
    # draft, the unconfirmed timeline) is classified once, there. Without a
    # verdict it is still never SUPPORTED, but it is not a server fault.
    gated = set(drafted_paths) | timeline_paths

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
                "doctor_gated": any(path == p or path.startswith(p + ".") for p in gated),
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
        # A SAFETY DOMAIN SENT TO EXTERNAL SEARCH CLOSES ONLY ON EVIDENCE (SAF-B).
        # Its content must come from the evidence retrieved for it (owner spec,
        # safety_domains). Staging 2026-10-10: stroke bdd24020 closed red flags
        # on the aspiration alert alone, and monitoring and stop criteria closed
        # on "the team should establish monitoring", supported by the record and
        # citing no evidence. Any one record-supported claim used to close the
        # domain; now a delivered, verified claim must cite retrieved evidence,
        # or the domain is a clinical evidence gap the doctor decides.
        evidence_cited = any(
            source["kind"] == "evidence"
            for row in linked if not row["withheld"] and row["state"] == "SUPPORTED"
            for source in row["sources"]
        )
        domain_without_evidence = bool(
            need.get("safety_domain") and need.get("external_search")
            and need["declared_state"] in {"SUPPORTED", "CLINICAL_EVIDENCE_GAP"}
            and not evidence_cited
        )
        if domain_without_evidence:
            unresolved.add("CLINICAL_EVIDENCE_GAP")
        ordered_states = [s for s in (
            "TECHNICAL_FAILURE", "CONFLICTING_SUPPORT", "CLINICAL_EVIDENCE_GAP",
            "PATIENT_FACT_MISSING", "INTERNAL_ASSET_GAP",
        ) if s in unresolved]
        state = ordered_states[0] if ordered_states else "SUPPORTED"
        # WHAT THE DOCTOR MUST DECIDE ON, judged on the DELIVERED plan (EV-5).
        # A withheld row is not in the plan: the verifier already refused it
        # and the plan discloses the withhold, so it can never make a need
        # unresolved a second time (staging a0ec0a4d: the only "blocking" row
        # was a withheld exercise beside 22 supported claims). A delivered row
        # in a gap state is the doctor's decision unless another review gate
        # already owns it; so is a need with no delivered supported claim.
        delivered = [r for r in linked if not r["withheld"]]
        gap_states = {"CLINICAL_EVIDENCE_GAP", "CONFLICTING_SUPPORT", "TECHNICAL_FAILURE"}
        decision_rows = [r["requirement_id"] for r in delivered
                         if r["state"] in gap_states and not r["review_dependency"]]
        uncovered = domain_without_evidence or (state in gap_states and not any(
            r["state"] == "SUPPORTED" or r["review_dependency"] for r in delivered
        ))
        needs.append(
            dict(
                need,
                state=state,
                unresolved_states=ordered_states,
                independently_supported=(state == "SUPPORTED" and supported),
                linked_claims_supported=supported,
                evidence_cited=evidence_cited,
                doctor_decision_required=bool(decision_rows) or uncovered,
                doctor_decision_requirement_ids=decision_rows,
                withheld_requirement_ids=[r["requirement_id"] for r in linked if r["withheld"]],
                review_deferred_requirement_ids=[r["requirement_id"] for r in linked if r["review_dependency"]],
                recommendation_ids=[r["requirement_id"] for r in linked],
            )
        )
    return {
        # /2: `generation_blocked` is gone. Coverage never stops a generation;
        # it states what the doctor must decide before approval.
        "contract": "recommendation-coverage/2",
        "language": language,
        "recommendations": rows,
        "asset_dependencies": assets,
        "intake_requirements": needs,
    }
