"""Claim paths and plan leaves: consequential leaves, canonical claim paths, leaf
claims, verification references and review items.

Moved from candidate_pipeline.py unchanged, except that function-local relative
imports now name the parent package (`from ..module import`). candidate_pipeline
re-exports the names other modules import from it.
"""

from __future__ import annotations

import json
import re

from typing import Any, Mapping, Sequence

from app.features.plan_generation.domain.finding_subjects import subject_at
from app.features.plan_generation.domain.plan_rows import FIELD as ROW_IDENTITY
from app.features.plan_generation.application.function_router import REPAIRABLE_VERDICTS
from app.features.plan_generation.application.pipeline.plan_metadata import (
    _DERIVED_TIMELINE_METADATA_FIELDS,
    _DERIVED_TIMELINE_PHASE_FIELDS,
    _NON_CLINICAL_PLAN_FIELDS,
    _PATIENT_IDENTITY_METADATA,
)


def leaf_json(value: Any) -> str:
    """A plan value as the models read it: its authored content, never the server's
    row identity (domain/plan_rows; an identity is not a clinical assertion)."""
    from app.features.plan_generation.domain.plan_rows import without_row_identity

    return json.dumps(without_row_identity(value), ensure_ascii=False, sort_keys=True)


def unverified_plan_content(
    plan: Mapping[str, Any],
    verdicts: Sequence[Mapping[str, Any]],
    *,
    require_supported: bool = True,
) -> list[str]:
    """Plan content that no verdict covers.

    THE GAP THIS CLOSES. Layer 3 adjudicates STATEMENTS; the patient reads the
    PLAN. Nothing joined them, so an exercise sitting in the plan body that no
    statement mentioned was never adjudicated at all — and verification was
    structurally incapable of removing, altering or even flagging it. A deep
    loaded squat at five days after a knee replacement would have travelled all
    the way to the patient with a PROCEED beside it.

    The default checks support for delivery. Coverage accounting separately
    accepts any explicit adjudication: a rejection is an answer, not silence.
    Neither mode lets an ancestor verdict cover an individual exercise.
    """
    supported = {
        str(row.get("claim_path") or "")
        for row in verdicts or []
        if str(row.get("verdict") or "") == "SUPPORTED"
        or (
            not require_supported
            and str(row.get("verdict") or "")
            in {
                "UNSUPPORTED",
                "NOT_APPLICABLE",
                "PATIENT_FACT_MISMATCH",
                "REGISTRY_MISMATCH",
                "LANGUAGE_MEANING_ERROR",
                "CONTRADICTED",
                "INSUFFICIENT_INFORMATION",
                "POLICY_VIOLATION",
            }
        )
    }

    # Each server-enumerated unit is the exact clinical content sent as a
    # question. Neither one child answer nor a broad ancestor answer can stand
    # in for its own verdict; both can leave sibling instructions unchecked.
    return [path for path in consequential_plan_leaves(plan) if path not in supported]


def verification_review_items(
    plan: Mapping[str, Any], verdicts: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Keep the actual rejection and requested clarification beside its draft item.

    This is review data, never a deliverable or permission to use the rejected
    instruction. No model prose is turned into a new patient fact.
    """
    issues: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in verdicts:
        verdict = str(row.get("verdict") or "")
        path = str(row.get("claim_path") or "")
        if verdict == "SUPPORTED" or not path or path in seen:
            continue
        seen.add(path)
        parts = path.split(".")
        label = path.replace("_", " ")
        # The item's own text, in the plan's language, so a doctor can tell
        # which item this is without an English wrapper (typed holds).
        # One rule for naming an item, shared with every finding (domain/finding_subjects).
        subject = (subject_at(path, plan=plan) or {}).get("text", "")
        if len(parts) >= 4 and parts[0] == "phases" and parts[2] == "exercises" and parts[1].isdigit():
            label = f"Phase {int(parts[1]) + 1}: {subject or 'exercise'}"
        issues.append(
            {
                "claim_path": path,
                "label": label,
                "subject": subject,
                "verdict": verdict,
                "reason_codes": list(row.get("reason_codes") or []),
                "source_ids": list(row.get("source_ids") or []),
                "requested_clarification": str(row.get("repair_instruction") or "").strip(),
                "automatic_repair_allowed": bool(
                    row.get("repairable") is True and verdict in REPAIRABLE_VERDICTS
                ),
            }
        )
    return issues


PLAN_FIELD_SEMANTICS: dict[str, str] = {
    "plan_metadata.start_date": (
        "Calendar start of the programme (ISO date). Consistent when it is on or "
        "after the last documented clinical date; needs no external evidence. "
        "Null means an unscheduled draft requiring the doctor's date before approval. "
        "Policy effective dates do not establish this patient's programme start."
    ),
    "plan_metadata.post_discharge_cap_weeks": (
        "Calendar bookkeeping: weeks after discharge the schedule may run when the "
        "record states such a limit; 0 means no separate cap and the plan follows "
        "total_duration_weeks. Consistent when it does not contradict "
        "total_duration_weeks; needs no external evidence."
    ),
    "plan_metadata.reward_day": (
        "Optional fixed weekly lighter/rest day. Consistent when it does not "
        "contradict the exercise frequencies; empty is a valid value."
    ),
}


def _has_clinical_content(value: Any) -> bool:
    """Ignore empty optional structure without dropping zero or false limits.

    A row's server identity (domain/plan_rows) is not content: an emptied row
    that still carries its occurrence id is empty."""
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, dict):
        return any(_has_clinical_content(child) for key, child in value.items() if key != ROW_IDENTITY)
    if isinstance(value, (list, tuple)):
        return any(_has_clinical_content(child) for child in value)
    return True


def claim_neighbourhood(path: str) -> str:
    """The part of the artifact a change to `path` can affect, from structure.

    This is tree shape, not clinical meaning: nothing here knows what a phase
    is. An item of a top-level section belongs to that section
    (`safety_alerts.4` -> `safety_alerts`); anything inside an indexed member of
    a collection belongs to that member (`phases.0.exercises.3` -> `phases.0`),
    so a changed dose is re-read against the rest of its own phase.
    """
    from ..disclosure_localization import PREFIX as DISCLOSURE_PREFIX

    # Source-localization claims are server-owned map entries with immutable,
    # independent source identities. Their opaque IDs are not array indexes.
    # Collapsing them to "statements" rechecked every unrelated translation.
    if str(path).startswith(DISCLOSURE_PREFIX):
        return str(path)
    segments = str(path).split(".")
    for index in range(len(segments) - 2, 0, -1):
        if segments[index].isdigit():
            return ".".join(segments[: index + 1])
    return segments[0]


def recheck_scope(repaired: Sequence[str], kept_paths: Sequence[str]) -> list[str]:
    """What a bounded repair obliges the verifier to read a second time.

    The repaired claims themselves — a repair nobody checked is an unverified
    sentence in a delivered plan — and the claims sharing their node of the
    plan tree, which is where a changed dose can contradict something that was
    supported before.

    NOT the whole artifact. Ten staging runs re-adjudicated 466 claims here to
    find 0 refutations, while 22 unchanged claims came back with a different
    answer that the caller discards by policy in favour of the first verdict.
    Asking a question whose answer is decided in advance is the definition of a
    wasted call, and this one cost about a fifth of every repaired run.
    """
    from ..disclosure_localization import PREFIX as DISCLOSURE_PREFIX

    if not repaired:
        return []
    roots = {claim_neighbourhood(path) for path in repaired}
    wanted = {str(path) for path in repaired}
    return [
        str(path)
        for path in kept_paths
        if str(path) in wanted
        or (
            not str(path).startswith(DISCLOSURE_PREFIX)
            and any(str(path) == root or str(path).startswith(root + ".") for root in roots)
        )
    ]


def consequential_plan_leaves(plan: Any, *, include_empty: bool = False) -> list[str]:
    """Server-enumerated clinical units, independent of required presence.

    A full exercise or top-level clinical section is one explicit question;
    phase headers/criteria and clinical metadata each have their own question.
    No optional text is invented. Only patient identity and workflow metadata
    are excluded, so a newly introduced clinical field defaults to verification.
    ``include_empty`` is only for idempotent structural pruning: a bounded
    repair can empty an existing clinical unit before its independent recheck.
    Empty units remain excluded from ordinary verification questions.
    """
    if not isinstance(plan, dict):
        return []
    leaves: list[str] = []
    for phase_index, phase in enumerate(plan.get("phases") or []):
        if not isinstance(phase, dict):
            continue
        for key, value in phase.items():
            # A phase's length is derived structure (`derive_timeline`): the
            # one timeline claim is `plan_metadata.total_duration_weeks`.
            if key in _DERIVED_TIMELINE_PHASE_FIELDS or key == ROW_IDENTITY:
                continue
            if key not in {"phase_number", "exercises"} and (
                include_empty or _has_clinical_content(value)
            ):
                leaves.append(f"phases.{phase_index}.{key}")
        for exercise_index, _ in enumerate(phase.get("exercises") or []):
            leaves.append(f"phases.{phase_index}.exercises.{exercise_index}")
    metadata = plan.get("plan_metadata")
    if isinstance(metadata, dict):
        for key, value in metadata.items():
            if key in _DERIVED_TIMELINE_METADATA_FIELDS:
                continue
            if key not in _PATIENT_IDENTITY_METADATA and (
                include_empty or _has_clinical_content(value)
            ):
                leaves.append(f"plan_metadata.{key}")
    for key, value in plan.items():
        if key in _NON_CLINICAL_PLAN_FIELDS or key in {"phases", "plan_metadata"}:
            continue
        if not include_empty and not _has_clinical_content(value):
            continue
        # Medication attributes are separate assertions. A charted dose and
        # frequency do not establish an authored route, duration or instruction.
        # The verifier receives the full row as context, but must adjudicate
        # each populated field; a blanket row verdict cannot cover all fields.
        if key == "medication_schedule" and isinstance(value, list):
            for index, item in enumerate(value):
                if not isinstance(item, dict):
                    if include_empty or _has_clinical_content(item):
                        leaves.append(f"{key}.{index}")
                    continue
                # Inclusion on this schedule (including temporal status) is a
                # claim as well. Its verdict cannot cover the fields below.
                if include_empty or _has_clinical_content(item):
                    leaves.append(f"{key}.{index}")
                for field, content in item.items():
                    if field in {"evidence_pmids", ROW_IDENTITY}:
                        continue
                    if include_empty or _has_clinical_content(content):
                        leaves.append(f"{key}.{index}.{field}")
            continue
        _section_leaves(key, value, include_empty, leaves)
    return leaves


def _section_leaves(path: str, value: Any, include_empty: bool, leaves: list[str]) -> None:
    """The verdict scopes of one top-level clinical section.

    ONE LEAF PER ITEM OF A CLINICAL LIST. As one leaf per section, a refusal
    of a single alert removed every alert, and `safety_alerts` is a section a
    plan must have: seven runs were held on that arithmetic (audit,
    2026-09-06). The verifier already answers per sentence; the server asks per
    sentence, so a refusal costs the sentence.

    ONE LEAF PER FIELD OF A CLINICAL OBJECT, by the same rule one level down.
    `diet_plan` was a single leaf, so the items of its lists had no verdict
    scope: on staging job f03ecbe8 (2026-10-04) Call 3 refused
    `diet_plan.additional_recommendations.0` and supported `diet_plan`, the
    refusal could neither be repaired nor pruned, and the recommendation was
    delivered unmarked (LM-9). Structure only: no field is named here.
    """
    if isinstance(value, dict) and value:
        for field, child in value.items():
            if field == ROW_IDENTITY:
                continue
            if include_empty or _has_clinical_content(child):
                _section_leaves(f"{path}.{field}", child, include_empty, leaves)
        return
    if isinstance(value, list) and len(value) > 1:
        for index, item in enumerate(value):
            if include_empty or _has_clinical_content(item):
                leaves.append(f"{path}.{index}")
        return
    leaves.append(path)


_BRACKET_INDEX = re.compile(r"\[(\d+)\]")


def canonical_claim_path(path: Any) -> str:
    """One spelling for a plan path, whatever the model wrote.

    Measured on staging (chain eef7c8cb -> 0fc424d0, 2026-09-05): the author
    wrote `plan.phases[0].exercises[0]`, `/plan/phases/0/exercises/0` and
    `phases.0.exercises.0` for the same leaf in consecutive rounds, so its
    support never landed on the leaf the server asked about and every
    exercise ended "uncovered". The server's form is dotted, zero-based,
    without a `plan` prefix: `phases.0.exercises.2`, `safety_alerts.1`,
    `medication_schedule.3`. A selector no path can resolve (`[*]`,
    `[name=...]`, `[0:2]`) is left as written and matches nothing.
    """
    text = str(path or "").strip()
    if not text:
        return ""
    text = text.replace("/", ".")
    text = _BRACKET_INDEX.sub(r".\1", text)
    text = re.sub(r"\.{2,}", ".", text).strip(".")
    if text == "plan":
        return ""
    if text.startswith("plan."):
        text = text[len("plan.") :]
    return text


def materialize_author_statement_references(
    statements: list[dict[str, Any]], plan: Any, refused: list[tuple[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """Resolve explicit null-text references without changing source or support.

    Resolution is against the raw authored plan, before naming, binding or
    timeline derivation. A reference cannot acquire subsequently supplied text.
    Only existing clinical units or their fields can be referenced; independent
    assertions and missing values require actual author text. No caller-owned
    object is mutated, including the durable raw provider response.

    `refused` (the pipeline passes it): a reference that resolves to nothing is
    ONE statement withheld, appended as (claim_path, reason), never the run.
    The wire admits a null text at any claim_path (it cannot name the plan's
    paths), so an unresolvable reference is the author's item, handled per
    item like an invented citation (contract conformance, 2026-10-12). Without
    `refused` it raises, as before.
    """
    leaves = consequential_plan_leaves(plan)
    result = []
    for statement in statements:
        if not isinstance(statement, dict) or statement.get("text", "") is not None:
            result.append(dict(statement) if isinstance(statement, dict) else statement)
            continue
        path = statement.get("claim_path")
        try:
            text = _referenced_text(path, plan, leaves)
        except ValueError as exc:
            if refused is None:
                raise
            refused.append((str(path or ""), str(exc).removeprefix("author_statement_reference: ")))
            continue
        result.append({**statement, "text": text})
    return result


def _referenced_text(path: Any, plan: Any, leaves: Any) -> str:
    if not isinstance(path, str) or path != canonical_claim_path(path) or not any(
        path == leaf or path.startswith(leaf + ".") for leaf in leaves
    ):
        raise ValueError("author_statement_reference: invalid clinical plan path")
    value = plan
    try:
        for part in path.split("."):
            if isinstance(value, list):
                if not part.isdecimal() or str(int(part)) != part:
                    raise ValueError("invalid index")
                value = value[int(part)]
            else:
                value = value[part]
    except (KeyError, IndexError, TypeError, ValueError):
        raise ValueError("author_statement_reference: missing plan value") from None
    if value is None or value == "" or value == [] or value == {}:
        raise ValueError("author_statement_reference: empty plan value")
    return value if isinstance(value, str) else leaf_json(value)


def canonicalise_claim_paths(statements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Statements with canonical paths; the author's spelling is kept beside."""
    out: list[dict[str, Any]] = []
    for statement in statements:
        if not isinstance(statement, dict):
            continue
        original = str(statement.get("claim_path") or "")
        canonical = canonical_claim_path(original) or original
        row = dict(statement)
        row["claim_path"] = canonical
        if canonical != original:
            row["authored_claim_path"] = original
        out.append(row)
    return out


# CITATION SCOPE ONLY. A verdict whose every code is about WHICH ids should
# have been cited ("PROVENANCE_INCOMPLETE", "PROVENANCE_SCOPE_FACT-14") is a
# bookkeeping objection the server owns for a server leaf. The pattern used to
# accept any `<X>_DOES_NOT_ENTAIL_<Y>` code as well, and the verifier writes
# that shape for CONTENT refusals: "EVIDENCE_DOES_NOT_ENTAIL_SPECIFIC_CHEST_
# PAIN_STOP_CRITERION" (staging 00bdaa68), "FACT_DOES_NOT_ENTAIL_PROSPECTIVE_
# STOP_RULE" (fd5d29f6), "EVIDENCE_DOES_NOT_ENTAIL_ACTION" (877faafd). Thirteen
# rejected safety leaves were re-classed SUPPORTED that way in 72 h of staging
# (2026-09-29) and ten were delivered. Only PROVENANCE_* is citation scope.
_PROVENANCE_CODE = re.compile(r"^(PROVENANCE_|VERDICT_SHARED_WITH_IDENTICAL_CLAIM$)")


def _provenance_only(codes: Any) -> bool:
    """True when every reason code speaks about citation scope, none about content."""
    names = [str(code) for code in (codes or []) if str(code).strip()]
    return bool(names) and all(_PROVENANCE_CODE.match(code) for code in names)


def with_plan_leaf_claims(
    statements: list[dict[str, Any]], plan: Any,
    *, authored_constraints: Sequence[Mapping[str, Any]] = (),
) -> list[dict[str, Any]]:
    """The author's statements, plus one server-made claim per unclaimed leaf.

    The claim's text is the leaf itself, so the adjudicator judges the dose
    the patient will read rather than a sentence about it, and it CARRIES the
    author's supporting statements for that leaf (same path or beneath it)
    with their citations, so the adjudicator sees why the author wrote it.
    Deterministic: it adds no call and no clinical content, only the question.
    """
    leaves = consequential_plan_leaves(plan)
    leaf_set = set(leaves)
    # Author statements AT a leaf path fold into that leaf's claim (the leaf is
    # the question, the statement is its support); statements beneath a leaf
    # stay separate claims and are also attached as support.
    remaining: list[dict[str, Any]] = []
    support_for: dict[str, list[dict[str, Any]]] = {path: [] for path in leaves}
    constraints_for: dict[str, list[dict[str, Any]]] = {path: [] for path in leaves}
    # Rebuilding a server leaf must preserve outstanding author constraints.
    # These are objections, not evidence: they deliberately carry no provenance.
    constraints = list(authored_constraints) + [
        row for statement in statements
        for row in (statement.get("authored_constraints") or [])
    ]
    for constraint in constraints:
        original = str(constraint.get("claim_path") or "")
        if not original:
            continue
        for path in leaves:
            if path == original or path.startswith(original + ".") or original.startswith(path + "."):
                row = dict(constraint)
                if row not in constraints_for[path]:
                    constraints_for[path].append(row)
    exact_for: dict[str, dict[str, Any]] = {}
    for statement in statements:
        if not isinstance(statement, dict):
            continue
        path = str(statement.get("claim_path") or "")
        provenance = statement.get("provenance") or {}
        # A refresh changes the server's question to the current plan value;
        # its earlier question is not a new source. Keep the author's original
        # support (including citations) instead of folding a server leaf into
        # itself. A repair may also supply real replacement provenance.
        support_rows = (
            [dict(row) for row in (statement.get("support") or []) if isinstance(row, dict)]
            if statement.get("server_leaf")
            else []
        )
        server_owned = (
            provenance.get("channel") == "DERIVED_STRUCTURE"
            and provenance.get("derivation_rule_id") == "server:plan-leaf"
        )
        if not statement.get("server_leaf") or not server_owned:
            support_rows.append(
                {
                    "text": str(statement.get("text") or ""),
                    "provenance": provenance,
                    "support_state": statement.get("support_state"),
                }
            )
        for leaf_path in leaves:
            # At the leaf, beneath it, or ABOVE it: a statement about
            # `safety_alerts` is support for `safety_alerts.2` as well, and
            # without this the per-item leaves would arrive unsupported.
            if (
                path == leaf_path
                or path.startswith(leaf_path + ".")
                or leaf_path.startswith(path + ".")
            ):
                for support_row in support_rows:
                    if support_row not in support_for[leaf_path]:
                        support_for[leaf_path].append(support_row)
        if path in leaf_set:
            exact_for.setdefault(path, statement)
        elif path and any(leaf_path.startswith(path + ".") for leaf_path in leaves):
            # A STATEMENT ABOUT A WHOLE LIST SECTION IS SUPPORT, NOT A QUESTION.
            # The server asks one question per item (`safety_alerts.0`, `.1`,
            # `.2`), and the sentence was attached to each of them above.
            # Submitted as a claim of its own it names nothing the repair can
            # patch: the verifier refused it, the gate withheld it as
            # `repair:NO_SUCH_LEAF`, and the doctor was told a path nobody
            # asked about was withheld (53 staging jobs; 42 of 47 author
            # responses on 2026-09-29 wrote a bare list name such as
            # `reassessment`, which the schema's own example invited).
            continue
        else:
            remaining.append(statement)
    added: list[dict[str, Any]] = []
    for path in leaves:
        leaf: Any = plan
        for part in path.split("."):
            leaf = (leaf or {})[int(part)] if part.isdigit() else (leaf or {}).get(part)
        exact = exact_for.get(path)
        claim: dict[str, Any] = {
            "claim_path": path,
            "text": "Plan leaf as authored: " + leaf_json(leaf),
            # SERVER PROVENANCE, ALWAYS. The leaf is the server's question, not
            # the author's claim: an author citation that fails membership is
            # visible to the verifier in `support` and costs the author's
            # statement, never the question about the leaf (an inherited bad
            # id withheld the leaf and left the exercise "uncovered").
            "provenance": {
                "channel": "DERIVED_STRUCTURE",
                "derivation_rule_id": "server:plan-leaf",
            },
            "support_state": str((exact or {}).get("support_state") or "SUPPORTED"),
            "support": support_for[path],
            "server_leaf": True,
        }
        if exact and exact.get("authored_claim_path"):
            claim["authored_claim_path"] = exact["authored_claim_path"]
        if constraints_for[path]:
            # A supported historical/source assertion can still ask the
            # Doctor for current parameters. Preserve both facts separately.
            if any(row.get("support_state") == "UNSUPPORTED" for row in constraints_for[path]):
                claim["support_state"] = "UNSUPPORTED"
            claim["authored_constraints"] = constraints_for[path]
        added.append(claim)
    return remaining + added


def verification_claim_reference(
    statement: dict[str, Any],
    plan: Any,
    disclosures: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """The claim as the verifier reads it, with nothing sent twice.

    A server-created plan leaf whose text is the byte-identical value at its
    path is referenced to that value in the complete plan (`plan_value_ref`).
    Its fixed label text and its fixed server provenance are not repeated on
    every leaf: `server_leaf: true` already says the provenance is the
    server's, and the verifier judges the value in `shared_context.plan`
    (about 175 characters a leaf, 48 leaves in the median verify request,
    staging 2026-10-04). Author statements, mismatching values and anything
    not created by the server stay explicit, so contradictions cannot
    disappear.

    A localization claim whose disclosure_source is byte-identical to an entry
    of the `disclosures` sent beside it in shared_context names that entry by
    its disclosure_id instead of repeating its source_text (2,255 characters
    in the median request). A source not present there stays inline.
    """
    source = statement.get("disclosure_source")
    if isinstance(source, Mapping) and source.get("disclosure_id"):
        if any(dict(row) == dict(source) for row in disclosures if isinstance(row, Mapping)):
            return {**statement, "disclosure_source": {"disclosure_id": source["disclosure_id"]}}
        return statement
    if (
        not statement.get("server_leaf")
        or (statement.get("provenance") or {}).get("derivation_rule_id") != "server:plan-leaf"
    ):
        return statement
    path = str(statement.get("claim_path") or "")
    value = plan
    try:
        for part in path.split("."):
            value = value[int(part)] if isinstance(value, list) and part.isdigit() else value[part]
    except (KeyError, IndexError, TypeError, ValueError):
        return statement
    expected = "Plan leaf as authored: " + leaf_json(value)
    if statement.get("text") != expected:
        return statement
    reference = {
        key: item for key, item in statement.items() if key not in ("text", "provenance")
    }
    reference["plan_value_ref"] = path
    return reference
